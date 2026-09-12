"""Ponto de entrada da aplicação FastAPI."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timezone
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import router as api_router
from app.config import get_settings
from app.observabilidade import MiddlewareCorrelacao, configurar_logging
from app.whatsapp import router as whatsapp_router
from app.whatsapp.client import ClienteMensagens

# Logging antes de tudo: qualquer evento emitido durante a subida já sai no formato
# configurado (JSON ou legível — ver ``app/observabilidade.py``).
configurar_logging()
log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Inicia/para recursos de longa duração (modelo de embeddings, scheduler)."""
    settings = get_settings()

    # Aquecimento do modelo local de embeddings (ADR-005): carrega uma vez, em thread,
    # para o primeiro turno com RAG não pagar o download/carga. Falha não derruba a app —
    # o RAG apenas responde sem contexto até o modelo ficar disponível.
    if settings.embedding_provider == "local":
        try:
            from app.llm.providers import LocalEmbeddingProvider, embedding_padrao

            provedor = embedding_padrao(settings)
            if isinstance(provedor, LocalEmbeddingProvider):
                await provedor.carregar_async()
        except Exception as exc:  # noqa: BLE001
            log.warning("Modelo local de embeddings não carregado: %s", exc)

    # Canal por QR Code (ADR-006): sobe uma tarefa que mantém a conexão com o
    # WhatsApp Web e atende as mensagens. No modo `meta` nada disso roda — quem
    # recebe é o webhook HTTP.
    canal_qr: asyncio.Task[None] | None = None
    cliente_qr: ClienteMensagens | None = None
    turnos_qr: Any = None
    if settings.usa_qr:
        try:
            from app.whatsapp.qr_client import ClienteQR, TurnosEmVoo, escutar, imprimir_qr

            def _deps_qr(cliente: ClienteQR) -> Any:
                from app.whatsapp import DependenciasWebhook

                return DependenciasWebhook(cliente=cliente)

            def _conectou(cliente: ClienteQR) -> None:
                nonlocal cliente_qr
                cliente_qr = cliente

            def _desconectou() -> None:
                nonlocal cliente_qr
                cliente_qr = None

            turnos_qr = TurnosEmVoo()
            canal_qr = asyncio.create_task(
                escutar(
                    _deps_qr,
                    nome_sessao=settings.whatsapp_qr_sessao,
                    banco=settings.whatsapp_qr_banco or None,
                    ao_mostrar_qr=imprimir_qr,
                    ao_conectar=_conectou,
                    ao_desconectar=_desconectou,
                    turnos=turnos_qr,
                )
            )

            def _canal_encerrou(tarefa: asyncio.Task[None]) -> None:
                """Sem isto, uma falha no canal some: ninguém aguarda a tarefa.

                O erro ficaria guardado nela até o encerramento da aplicação, e o
                sintoma seria só a ausência do QR Code — sem uma linha no log.
                """
                _desconectou()
                if tarefa.cancelled():
                    return
                erro = tarefa.exception()
                if erro is not None:
                    log.error("Canal do WhatsApp por QR Code caiu: %s", erro, exc_info=erro)

            canal_qr.add_done_callback(_canal_encerrou)
            log.info(
                "Canal do WhatsApp por QR Code iniciando (sessão %s).", settings.whatsapp_qr_sessao
            )
        except Exception as exc:  # noqa: BLE001 — sem o canal, a API REST continua servindo
            log.warning("Canal por QR Code não iniciado: %s", exc)

    scheduler = None
    try:
        from apscheduler.schedulers.asyncio import AsyncIOScheduler
        from apscheduler.triggers.interval import IntervalTrigger

        from app.db import SessionLocal
        from app.scheduler import (
            INTERVALO_AVISOS_SEGUNDOS,
            INTERVALO_EXPIRACAO_SEGUNDOS,
            INTERVALO_RETOMADA_SEGUNDOS,
            AvisoMaterial,
            DependenciasDisparo,
            DependenciasMaterial,
            avisar_materiais_com_erro,
            disparar_sessoes_pendentes,
            expirar_sessoes_ociosas,
            retomar_materiais_travados,
        )
        from app.whatsapp.client import WhatsAppClient, WhatsAppError

        cliente_meta = None if settings.usa_qr else WhatsAppClient(settings)

        def _cliente_disponivel() -> ClienteMensagens | None:
            if settings.usa_qr:
                if canal_qr is None or canal_qr.done():
                    return None
                return cliente_qr
            return cliente_meta

        async def _tick() -> None:
            cliente = _cliente_disponivel()
            if cliente is None:
                log.warning("Disparo adiado: canal do WhatsApp indisponível.")
                return
            async with SessionLocal() as session:
                await disparar_sessoes_pendentes(session, deps=DependenciasDisparo(cliente=cliente))

        async def _tick_expiracao() -> None:
            async with SessionLocal() as session:
                await expirar_sessoes_ociosas(session)

        # RF05 §5: a URL que falha precisa chegar a quem mandou o link, não só ao
        # dashboard. O scheduler não conhece WhatsApp; é aqui que o protocolo de
        # aviso ganha um canal de verdade.
        async def _enviar_aviso(aviso: AvisoMaterial) -> None:
            cliente = _cliente_disponivel()
            if cliente is None:
                raise WhatsAppError("Canal do WhatsApp indisponível para o aviso.")
            await cliente.send_text(aviso.telefone, aviso.texto)

        deps_material = DependenciasMaterial(avisar=_enviar_aviso)

        async def _tick_materiais() -> None:
            async with SessionLocal() as session:
                await retomar_materiais_travados(session, deps=deps_material)

        async def _tick_avisos() -> None:
            if _cliente_disponivel() is None:
                log.warning("Avisos adiados: canal do WhatsApp indisponível.")
                return
            async with SessionLocal() as session:
                await avisar_materiais_com_erro(session, deps=deps_material)

        scheduler = AsyncIOScheduler()
        scheduler.add_job(
            _tick, IntervalTrigger(seconds=settings.scheduler_intervalo_segundos), id="sessoes"
        )
        # Roda já na subida (`next_run_time`) e só depois entra no intervalo: se a app ficou fora
        # do ar, a limpeza acontece ANTES do primeiro tique do disparo (que só vem daqui a
        # SCHEDULER_INTERVALO_SEGUNDOS) e o aluno não recebe uma enxurrada de conversas atrasadas.
        scheduler.add_job(
            _tick_expiracao,
            IntervalTrigger(seconds=INTERVALO_EXPIRACAO_SEGUNDOS),
            id="expiracao_sessoes",
            next_run_time=datetime.now(timezone.utc),
        )
        # Também na subida: se a app ficou fora do ar, há material preso em
        # `processando` desde antes da queda e o aluno está esperando desde então.
        scheduler.add_job(
            _tick_materiais,
            IntervalTrigger(seconds=INTERVALO_RETOMADA_SEGUNDOS),
            id="retomada_materiais",
            next_run_time=datetime.now(timezone.utc),
        )
        scheduler.add_job(
            _tick_avisos,
            IntervalTrigger(seconds=INTERVALO_AVISOS_SEGUNDOS),
            id="avisos_materiais",
        )
        scheduler.start()
        log.info(
            "Scheduler iniciado (disparo %ss, expiração %ss).",
            settings.scheduler_intervalo_segundos,
            INTERVALO_EXPIRACAO_SEGUNDOS,
        )
    except Exception as exc:  # noqa: BLE001 — em dev sem banco, seguimos sem scheduler
        log.warning("Scheduler não iniciado: %s", exc)
    yield
    # O turno em andamento vem antes de derrubar o canal: ele ainda tem
    # mensagens a enviar, e cada uma só é gravada depois que o transporte
    # confirma (SPEC-RF01 §6). Cancelar primeiro deixa o aluno com metade da
    # conversa — uma correção sem a resposta do tutor — e sem registro do resto.
    if turnos_qr is not None and not await turnos_qr.aguardar():
        log.warning(
            "Encerrando com %d turno(s) ainda em andamento; respostas podem ter sido cortadas.",
            turnos_qr.ativos,
        )
    if canal_qr is not None:
        canal_qr.cancel()
        with suppress(asyncio.CancelledError):
            await canal_qr
    if scheduler:
        scheduler.shutdown(wait=False)
    # Deixa a indexação de materiais em curso terminar: o aluno já recebeu
    # "Recebi o link!", então cancelar aqui perderia o trabalho em silêncio.
    try:
        from app.agents.services import tarefas_padrao

        await tarefas_padrao().aguardar()
    except Exception as exc:  # noqa: BLE001 — encerramento nunca deve falhar por isto
        log.warning("Tarefas em segundo plano não drenadas: %s", exc)


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title=settings.app_name, version="0.1.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    # Adicionado por último, logo é o middleware mais externo: toda requisição — inclusive
    # a que o CORS rejeita — ganha identificador de correlação e um evento de conclusão.
    app.add_middleware(MiddlewareCorrelacao)
    app.include_router(api_router, prefix=settings.api_prefix)
    app.include_router(whatsapp_router)

    @app.get("/health", tags=["infra"])
    async def health() -> dict[str, str]:
        return {"status": "ok", "env": settings.app_env}

    return app


app = create_app()
