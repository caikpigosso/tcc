"""Ponto de entrada da aplicação FastAPI."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import router as api_router
from app.config import get_settings
from app.whatsapp import router as whatsapp_router

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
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

    scheduler = None
    try:
        from apscheduler.schedulers.asyncio import AsyncIOScheduler
        from apscheduler.triggers.interval import IntervalTrigger

        from app.db import SessionLocal
        from app.scheduler import (
            INTERVALO_EXPIRACAO_SEGUNDOS,
            disparar_sessoes_pendentes,
            expirar_sessoes_ociosas,
        )

        async def _tick() -> None:
            async with SessionLocal() as session:
                await disparar_sessoes_pendentes(session)

        async def _tick_expiracao() -> None:
            async with SessionLocal() as session:
                await expirar_sessoes_ociosas(session)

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
        scheduler.start()
        log.info(
            "Scheduler iniciado (disparo %ss, expiração %ss).",
            settings.scheduler_intervalo_segundos,
            INTERVALO_EXPIRACAO_SEGUNDOS,
        )
    except Exception as exc:  # noqa: BLE001 — em dev sem banco, seguimos sem scheduler
        log.warning("Scheduler não iniciado: %s", exc)
    yield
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
    app.include_router(api_router, prefix=settings.api_prefix)
    app.include_router(whatsapp_router)

    @app.get("/health", tags=["infra"])
    async def health() -> dict[str, str]:
        return {"status": "ok", "env": settings.app_env}

    return app


app = create_app()
