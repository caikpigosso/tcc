"""Jobs periódicos: sessões proativas (RF04) e materiais de contexto (RF05).

Quatro jobs, todos idempotentes e tolerantes a falha:

``disparar_sessoes_pendentes`` (RF04 §6)
    Roda a cada ``SCHEDULER_INTERVALO_SEGUNDOS``: busca sessões ``pendente`` já
    vencidas, reserva cada uma com um UPDATE condicional (duas réplicas do
    scheduler não disparam a mesma sessão duas vezes) e invoca o grafo em
    ``modo='proativo'``.

``expirar_sessoes_ociosas`` (RF04 §8)
    Roda a cada ``INTERVALO_EXPIRACAO_SEGUNDOS``: fecha as sessões que ficaram
    ``em_andamento`` sem resposta do aluno e descarta as ``pendente`` atrasadas
    demais para virarem conversa.

``retomar_materiais_travados`` (RF05 §5)
    Roda a cada ``INTERVALO_RETOMADA_SEGUNDOS``: reprocessa o material que ficou
    preso em ``processando`` porque o processo morreu no meio do pipeline, e
    desiste (marcando ``erro``) do que passou de ``PRAZO_DESISTENCIA_MATERIAL``.

``avisar_materiais_com_erro`` (RF05 §5, critério "URL inválida → tutor avisa")
    Roda a cada ``INTERVALO_AVISOS_SEGUNDOS``: manda ao aluno, pelo canal
    injetado, o motivo real pelo qual a URL não pôde ser usada.

Falha em um item não derruba os demais do lote: o erro é registrado, a
transação é desfeita e o laço segue para o próximo.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import partial
from typing import Any, Protocol, cast
from zoneinfo import ZoneInfo

from sqlalchemy import ColumnElement, CursorResult, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.delivery import registrar_entrega
from app.agents.runner import ServicosTurno, agora_utc, carregar_chaves, com_fuso, processar_turno
from app.config import get_settings
from app.db import (
    MaterialContexto,
    Mensagem,
    Remetente,
    SessaoEstudo,
    StatusMaterial,
    StatusSessao,
    Usuario,
)
from app.observabilidade import escopo_correlacao
from app.rag.retriever import (
    MOTIVO_TEMPO_ESGOTADO,
    ROTULO_ERRO,
    RAGService,
    aviso_pendente,
    criar_rag_do_usuario,
    mensagem_de_falha,
    motivo_do_rotulo,
    rotulo_erro,
    rotulo_processando,
    tentativa_do_rotulo,
)
from app.voice.base import TTSProvider
from app.whatsapp.client import ClienteMensagens, WhatsAppClient, enviar_respostas

log = logging.getLogger(__name__)

_PASSO_RECORRENCIA: dict[str, timedelta] = {
    "diaria": timedelta(days=1),
    "semanal": timedelta(days=7),
}

# RF04 §8: sessão em andamento e sem resposta do aluno por este tempo vira ``expirada``.
# O limite é inclusivo (silêncio de exatamente 24 h já expira), como manda o "em 24 h" do SPEC.
JANELA_SEM_RESPOSTA = timedelta(hours=24)

# Atraso máximo entre a hora combinada e o disparo. Uma sessão pendente mais atrasada que isto
# (a app ficou fora do ar, por exemplo) não vira conversa fora de hora: expira. O tutor prometeu
# "te chamo em 12/09 às 19:00" (SPEC-RF04 §4); aparecer um dia depois quebra a promessa.
ATRASO_MAXIMO_DISPARO = timedelta(hours=24)

# Intervalo do job de expiração no lifespan. A janela é de horas, então não faz sentido varrer a
# tabela a cada minuto como o disparo faz.
INTERVALO_EXPIRACAO_SEGUNDOS = 15 * 60


@dataclass
class DependenciasDisparo:
    """Colaboradores externos do job — substituídos por dublês nos testes."""

    cliente: ClienteMensagens | None = None
    tts: TTSProvider | None = None
    servicos: ServicosTurno | None = None
    agora: Callable[[], datetime] = agora_utc

    def obter_cliente(self) -> ClienteMensagens:
        return self.cliente if self.cliente is not None else WhatsAppClient(get_settings())


async def sessoes_pendentes(
    session: AsyncSession, agora: datetime | None = None
) -> list[SessaoEstudo]:
    """Sessões com ``status='pendente'`` e ``data_agendada <= agora``."""
    agora = agora or datetime.now(timezone.utc)
    stmt = (
        select(SessaoEstudo)
        .where(SessaoEstudo.status == StatusSessao.PENDENTE)
        .where(SessaoEstudo.data_agendada <= agora)
        .order_by(SessaoEstudo.data_agendada)
    )
    return list((await session.scalars(stmt)).all())


def proxima_ocorrencia(
    base: datetime, recorrencia: str | None, *, fuso: str, agora: datetime
) -> datetime | None:
    """Próxima data de uma sessão recorrente, em UTC.

    A soma é feita no fuso do aluno para preservar a hora do relógio de parede
    (uma sessão das 19h continua às 19h depois de uma virada de horário de
    verão). Se a base ficou para trás, avança até passar de ``agora``.
    """
    passo = _PASSO_RECORRENCIA.get(recorrencia or "")
    if passo is None:
        return None
    try:
        tz: timezone | ZoneInfo = ZoneInfo(fuso)
    except (KeyError, ValueError):
        log.warning("Fuso horário desconhecido (%s); usando UTC.", fuso)
        tz = timezone.utc

    limite = com_fuso(agora).astimezone(tz)
    proxima = com_fuso(base).astimezone(tz) + passo
    while proxima <= limite:
        proxima += passo
    return proxima.astimezone(timezone.utc)


async def _transicionar(
    session: AsyncSession, sessao_id: str, *, de: StatusSessao, para: StatusSessao
) -> bool:
    """Troca o status de uma sessão só se ela ainda estiver em ``de``.

    O UPDATE condicional faz as vezes do ``SELECT ... FOR UPDATE SKIP LOCKED``
    (SPEC-RF04 §6) e funciona também em bancos sem essa cláusula: quem alterar a
    linha primeiro leva; os demais veem ``rowcount == 0`` e seguem adiante. É o
    que garante que duas réplicas do scheduler não disparem — nem expirem — a
    mesma sessão duas vezes, e que reexecutar um job não faça efeito nenhum.
    """
    resultado = cast(
        "CursorResult[Any]",
        await session.execute(
            update(SessaoEstudo)
            .where(SessaoEstudo.id == sessao_id, SessaoEstudo.status == de)
            .values(status=para)
        ),
    )
    await session.commit()
    return bool(resultado.rowcount)


async def _reservar(session: AsyncSession, sessao_id: str) -> bool:
    """Marca ``em_andamento`` só se ainda estiver ``pendente``."""
    return await _transicionar(
        session, sessao_id, de=StatusSessao.PENDENTE, para=StatusSessao.EM_ANDAMENTO
    )


async def _reagendar(session: AsyncSession, sessao: SessaoEstudo, agora: datetime) -> None:
    """Cria a próxima ocorrência de uma sessão recorrente (RF04 §5)."""
    usuario = await session.get(Usuario, sessao.usuario_id)
    fuso = usuario.fuso_horario if usuario is not None else get_settings().fuso_padrao
    proxima = proxima_ocorrencia(sessao.data_agendada, sessao.recorrencia, fuso=fuso, agora=agora)
    if proxima is None:
        return
    session.add(
        SessaoEstudo(
            usuario_id=sessao.usuario_id,
            agente_id=sessao.agente_id,
            data_agendada=proxima,
            status=StatusSessao.PENDENTE,
            topico_contexto=sessao.topico_contexto,
            recorrencia=sessao.recorrencia,
        )
    )
    log.info("Recorrência %s reagendada para a sessão %s.", sessao.recorrencia, sessao.id)


async def _disparar_uma(
    session: AsyncSession, sessao: SessaoEstudo, agora: datetime, deps: DependenciasDisparo
) -> None:
    """Invoca o grafo em modo proativo e entrega a saudação ao aluno."""
    usuario = await session.get(Usuario, sessao.usuario_id)
    if usuario is None:
        log.warning("Sessão %s sem usuário correspondente; nada a enviar.", sessao.id)
        return

    respostas = await processar_turno(
        session,
        usuario,
        texto="",
        modo="proativo",
        sessao_estudo=sessao,
        servicos=deps.servicos,
    )
    if respostas:
        chaves = await carregar_chaves(session, usuario)
        await enviar_respostas(
            deps.obter_cliente(),
            usuario.telefone_whatsapp,
            respostas,
            tts=deps.tts,
            chaves_voz=chaves.voz,
            on_sent=partial(registrar_entrega, session),
        )
    await _reagendar(session, sessao, agora)
    await session.commit()


async def disparar_sessoes_pendentes(
    session: AsyncSession, *, deps: DependenciasDisparo | None = None
) -> int:
    """Dispara todas as sessões vencidas. Retorna quantas foram efetivamente enviadas."""
    deps = deps or DependenciasDisparo()
    agora = com_fuso(deps.agora())
    # Só os identificadores: um `rollback` no meio do lote expira os objetos ORM
    # carregados antes dele, e recarregar por id é sempre seguro.
    pendentes = [s.id for s in await sessoes_pendentes(session, agora)]

    disparadas = 0
    for sessao_id in pendentes:
        # Sessão proativa não nasce de requisição HTTP, então o escopo de
        # correlação começa aqui: sem ele, os eventos de várias sessões
        # disparadas no mesmo tique se misturariam no log.
        with escopo_correlacao():
            try:
                if not await _reservar(session, sessao_id):
                    log.info("Sessão %s já reservada por outra instância.", sessao_id)
                    continue
                sessao = await session.get(SessaoEstudo, sessao_id)
                if sessao is None:  # cancelada e removida entre a consulta e a reserva
                    continue
                await _disparar_uma(session, sessao, agora, deps)
            except Exception:
                # A reserva já foi commitada, então a sessão não volta para a fila:
                # melhor deixá-la em andamento do que reenviar em laço a cada minuto.
                await session.rollback()
                log.exception("Falha ao disparar a sessão %s; seguindo com as demais.", sessao_id)
            else:
                disparadas += 1
    return disparadas


# ------------------------------------------------------------------------ expiração
def _marco_do_silencio() -> ColumnElement[datetime]:
    """Instante a partir do qual se conta o silêncio do aluno numa sessão.

    Na ordem, o primeiro que existir:

    1. a **última** mensagem do aluno — é ela que mede "sem resposta"; enquanto o
       aluno responde, o relógio reinicia;
    2. a **primeira** mensagem do agente — quando o aluno nunca respondeu, o
       silêncio começa na hora em que o tutor chamou. Usar a última fala do
       agente deixaria o tutor adiar a expiração falando sozinho;
    3. ``data_agendada`` — sessão sem mensagem nenhuma (o disparo reservou a
       sessão e quebrou antes de enviar).
    """
    ultima_do_aluno = (
        select(func.max(Mensagem.enviada_em))
        .where(Mensagem.sessao_id == SessaoEstudo.id, Mensagem.remetente == Remetente.ALUNO)
        .correlate(SessaoEstudo)
        .scalar_subquery()
    )
    primeira_do_agente = (
        select(func.min(Mensagem.enviada_em))
        .where(Mensagem.sessao_id == SessaoEstudo.id, Mensagem.remetente == Remetente.AGENTE)
        .correlate(SessaoEstudo)
        .scalar_subquery()
    )
    return func.coalesce(ultima_do_aluno, primeira_do_agente, SessaoEstudo.data_agendada)


async def sessoes_ociosas(session: AsyncSession, agora: datetime | None = None) -> list[str]:
    """Ids das sessões ``em_andamento`` caladas há ``JANELA_SEM_RESPOSTA`` (RF04 §8).

    Devolve ids, e não objetos ORM: um ``rollback`` no meio do lote expiraria os
    objetos carregados antes dele.
    """
    agora = com_fuso(agora or datetime.now(timezone.utc))
    stmt = (
        select(SessaoEstudo.id)
        .where(SessaoEstudo.status == StatusSessao.EM_ANDAMENTO)
        .where(_marco_do_silencio() <= agora - JANELA_SEM_RESPOSTA)
        .order_by(SessaoEstudo.data_agendada)
    )
    return list((await session.scalars(stmt)).all())


async def sessoes_atrasadas(session: AsyncSession, agora: datetime | None = None) -> list[str]:
    """Ids das sessões ``pendente`` atrasadas além de ``ATRASO_MAXIMO_DISPARO``."""
    agora = com_fuso(agora or datetime.now(timezone.utc))
    stmt = (
        select(SessaoEstudo.id)
        .where(SessaoEstudo.status == StatusSessao.PENDENTE)
        .where(SessaoEstudo.data_agendada <= agora - ATRASO_MAXIMO_DISPARO)
        .order_by(SessaoEstudo.data_agendada)
    )
    return list((await session.scalars(stmt)).all())


async def _expirar_lote(
    session: AsyncSession, ids: Iterable[str], *, de: StatusSessao, agora: datetime
) -> int:
    """Expira cada id do lote; erro em um não impede os demais."""
    expiradas = 0
    for sessao_id in ids:
        try:
            if not await _transicionar(session, sessao_id, de=de, para=StatusSessao.EXPIRADA):
                # O aluno respondeu (ou outra réplica expirou) entre a consulta e o UPDATE.
                log.info("Sessão %s mudou de estado antes da expiração; nada a fazer.", sessao_id)
                continue
        except Exception:
            await session.rollback()
            log.exception("Falha ao expirar a sessão %s; seguindo com as demais.", sessao_id)
            continue

        expiradas += 1
        log.info("Sessão %s expirada (estava %s).", sessao_id, de.value)
        if de is StatusSessao.PENDENTE:
            # A sessão atrasada nunca foi disparada, então ninguém criou a próxima
            # ocorrência: sem isto, uma queda da app mataria a rotina do aluno.
            # A que veio de ``em_andamento`` já foi reagendada no disparo — reagendar
            # de novo duplicaria a agenda.
            try:
                await _reagendar_apos_expirar(session, sessao_id, agora)
            except Exception:
                await session.rollback()
                log.exception(
                    "Sessão %s expirada, mas a recorrência não foi reagendada.", sessao_id
                )
    return expiradas


async def _reagendar_apos_expirar(session: AsyncSession, sessao_id: str, agora: datetime) -> None:
    """Mantém viva a recorrência de uma sessão pendente que expirou sem disparar."""
    sessao = await session.get(SessaoEstudo, sessao_id)
    if sessao is None or not sessao.recorrencia:
        return
    await _reagendar(session, sessao, agora)
    await session.commit()


async def expirar_sessoes_ociosas(session: AsyncSession, *, agora: datetime | None = None) -> int:
    """Expira sessões paradas (RF04 §8). Retorna quantas mudaram para ``expirada``.

    Dois casos, ambos deixando a sessão em ``expirada``:

    * ``em_andamento`` sem resposta do aluno há ``JANELA_SEM_RESPOSTA`` — o tutor
      chamou e ninguém apareceu. Ficar em andamento para sempre seguraria a janela
      de reaproveitamento de sessão do runner e falsearia as métricas do dashboard;
    * ``pendente`` atrasada além de ``ATRASO_MAXIMO_DISPARO`` — melhor não chamar
      do que chamar um dia depois da hora combinada.

    Sessões ``concluida``, ``cancelada`` e já ``expirada`` não são tocadas: o
    UPDATE condicional só age sobre o status esperado.
    """
    agora = com_fuso(agora or datetime.now(timezone.utc))
    expiradas = await _expirar_lote(
        session, await sessoes_ociosas(session, agora), de=StatusSessao.EM_ANDAMENTO, agora=agora
    )
    expiradas += await _expirar_lote(
        session, await sessoes_atrasadas(session, agora), de=StatusSessao.PENDENTE, agora=agora
    )
    return expiradas


# ------------------------------------------------------------------------ materiais
# Indexar uma URL leva segundos (SPEC-RF05: "em < 60 s material fica processado"). Um
# material ainda em ``processando`` depois deste prazo não está lento: quem o pegou morreu
# no meio do pipeline. A folga existe para nunca disputar um material que ainda está sendo
# processado de verdade — dois crawlers na mesma página são trabalho jogado fora.
PRAZO_RETOMADA_MATERIAL = timedelta(minutes=15)

# Teto da retomada. Passado isto desde que o aluno mandou o link, o material vira ``erro``
# (motivo ``tempo_esgotado``) e o aluno é avisado. É o que impede a retentativa infinita:
# não há coluna de tentativas, mas há ``criado_em``, e ele limita o orçamento a
# ``PRAZO_DESISTENCIA_MATERIAL / INTERVALO_RETOMADA_SEGUNDOS`` passadas (24, nos valores
# atuais). Ver ``app/scheduler/AGENTS.md`` para a discussão do trade-off.
PRAZO_DESISTENCIA_MATERIAL = timedelta(hours=6)

# Intervalos dos dois jobs no lifespan. A retomada é rara e cara (crawler + embeddings);
# o aviso é barato e o aluno está esperando resposta, então roda de minuto em minuto.
INTERVALO_RETOMADA_SEGUNDOS = 15 * 60
INTERVALO_AVISOS_SEGUNDOS = 60


@dataclass(frozen=True)
class AvisoMaterial:
    """Aviso pronto para entrega: quem, por qual URL, por quê e com que texto."""

    usuario_id: str
    telefone: str
    url: str
    motivo: str
    texto: str


class EnviadorAviso(Protocol):
    """Canal por onde o aviso chega ao aluno.

    O scheduler não conhece WhatsApp nenhum: quem liga o protocolo ao
    ``WhatsAppClient`` é o ``lifespan`` de ``app/main.py``, como já faz com o
    ``cliente`` de :class:`DependenciasDisparo`. Nos testes é um dublê que só
    guarda o que receberia.
    """

    async def __call__(self, aviso: AvisoMaterial) -> None: ...


#: Monta o ``RAGService`` de um aluno (chaves dele, decifradas em memória).
FabricaRag = Callable[[str], Awaitable[RAGService]]


@dataclass
class DependenciasMaterial:
    """Colaboradores externos dos jobs de material — dublês nos testes.

    ``avisar=None`` significa "sem canal configurado": o job de aviso não faz
    nada e o material com erro segue só no dashboard.
    """

    rag: FabricaRag = criar_rag_do_usuario
    avisar: EnviadorAviso | None = None
    agora: Callable[[], datetime] = agora_utc


@dataclass(frozen=True)
class ResultadoRetomada:
    """Contagem de uma passada de :func:`retomar_materiais_travados`."""

    reprocessados: int = 0
    desistidos: int = 0


async def materiais_travados(session: AsyncSession, agora: datetime | None = None) -> list[str]:
    """Ids de materiais presos em ``processando`` além do prazo, mas ainda salváveis.

    O limite de baixo evita brigar com uma indexação que ainda está rodando; o de
    cima deixa de fora os que já viraram caso de desistência. Devolve ids, e não
    objetos ORM: um ``rollback`` no meio do lote expiraria os carregados antes.
    """
    agora = com_fuso(agora or datetime.now(timezone.utc))
    stmt = (
        select(MaterialContexto.id)
        .where(MaterialContexto.status == StatusMaterial.PROCESSANDO)
        .where(MaterialContexto.criado_em <= agora - PRAZO_RETOMADA_MATERIAL)
        .where(MaterialContexto.criado_em > agora - PRAZO_DESISTENCIA_MATERIAL)
        .order_by(MaterialContexto.criado_em)
    )
    return list((await session.scalars(stmt)).all())


async def materiais_perdidos(session: AsyncSession, agora: datetime | None = None) -> list[str]:
    """Ids de materiais em ``processando`` há mais que ``PRAZO_DESISTENCIA_MATERIAL``."""
    agora = com_fuso(agora or datetime.now(timezone.utc))
    stmt = (
        select(MaterialContexto.id)
        .where(MaterialContexto.status == StatusMaterial.PROCESSANDO)
        .where(MaterialContexto.criado_em <= agora - PRAZO_DESISTENCIA_MATERIAL)
        .order_by(MaterialContexto.criado_em)
    )
    return list((await session.scalars(stmt)).all())


async def materiais_a_avisar(session: AsyncSession) -> list[str]:
    """Ids de materiais com erro cujo aluno ainda não foi avisado.

    O prefixo do rótulo é o registro durável do aviso: ``erro:`` = pendente,
    ``avisado:`` = entregue. Sem coluna própria, é o filtro possível — e ele roda
    no banco, não em Python.
    """
    stmt = (
        select(MaterialContexto.id)
        .where(MaterialContexto.status == StatusMaterial.ERRO)
        .where(MaterialContexto.titulo.like(f"{ROTULO_ERRO}:%"))
        .order_by(MaterialContexto.criado_em)
    )
    return list((await session.scalars(stmt)).all())


async def _trocar_rotulo(
    session: AsyncSession,
    material_id: str,
    *,
    de: str | None,
    para: str,
    status: StatusMaterial,
    novo_status: StatusMaterial | None = None,
) -> bool:
    """Troca o rótulo de controle de um material só se ele ainda for ``de``.

    É o :func:`_transicionar` dos materiais: um UPDATE condicional cujo
    ``rowcount`` decide quem levou. Como o rótulo do placeholder carrega o número
    da tentativa, ele muda a cada retomada — duas réplicas que leiam o mesmo
    valor não conseguem reservar o mesmo material, e reexecutar o job não faz
    efeito nenhum.
    """
    igual_ao_atual = (
        MaterialContexto.titulo.is_(None) if de is None else MaterialContexto.titulo == de
    )
    valores: dict[str, Any] = {"titulo": para}
    if novo_status is not None:
        valores["status"] = novo_status
    resultado = cast(
        "CursorResult[Any]",
        await session.execute(
            update(MaterialContexto)
            .where(
                MaterialContexto.id == material_id,
                MaterialContexto.status == status,
                igual_ao_atual,
            )
            .values(**valores)
        ),
    )
    await session.commit()
    return bool(resultado.rowcount)


async def _material_em_processamento(
    session: AsyncSession, material_id: str
) -> tuple[str, str, str | None] | None:
    """``(usuario_id, url, rótulo)`` de um material ainda em ``processando``."""
    linha = (
        await session.execute(
            select(
                MaterialContexto.usuario_id,
                MaterialContexto.url_origem,
                MaterialContexto.titulo,
            ).where(
                MaterialContexto.id == material_id,
                MaterialContexto.status == StatusMaterial.PROCESSANDO,
            )
        )
    ).first()
    return None if linha is None else (linha[0], linha[1], linha[2])


async def _retomar_um(session: AsyncSession, material_id: str, deps: DependenciasMaterial) -> bool:
    """Reserva o material e manda o ``RAGService`` refazer o pipeline dele."""
    dados = await _material_em_processamento(session, material_id)
    if dados is None:  # já terminou (ou sumiu) entre a consulta e agora
        return False
    usuario_id, url, rotulo = dados
    tentativa = tentativa_do_rotulo(rotulo) + 1
    if not await _trocar_rotulo(
        session,
        material_id,
        de=rotulo,
        para=rotulo_processando(tentativa),
        status=StatusMaterial.PROCESSANDO,
    ):
        log.info("Material %s já retomado por outra instância.", material_id)
        return False

    rag = await deps.rag(usuario_id)
    # ``reprocessar_url`` (e não ``registrar_url``) de propósito: abrir um placeholder
    # novo zeraria o ``criado_em``, que é justamente o relógio da desistência. Ele
    # reescreve as linhas da URL num único DELETE+INSERT, então a UniqueConstraint
    # continua respeitada e nenhum chunk é duplicado.
    await rag.reprocessar_url(usuario_id, url)
    log.info("Material %s retomado (tentativa %d): %s", material_id, tentativa, url)
    return True


async def _desistir_de_um(session: AsyncSession, material_id: str) -> bool:
    """Marca como ``erro`` o material que passou do prazo, com aviso pendente."""
    dados = await _material_em_processamento(session, material_id)
    if dados is None:
        return False
    _, url, rotulo = dados
    if not await _trocar_rotulo(
        session,
        material_id,
        de=rotulo,
        para=rotulo_erro(MOTIVO_TEMPO_ESGOTADO),
        status=StatusMaterial.PROCESSANDO,
        novo_status=StatusMaterial.ERRO,
    ):
        return False
    log.warning(
        "Material %s desistido depois de %s em processando (%d tentativas): %s",
        material_id,
        PRAZO_DESISTENCIA_MATERIAL,
        tentativa_do_rotulo(rotulo),
        url,
    )
    return True


async def retomar_materiais_travados(
    session: AsyncSession, *, deps: DependenciasMaterial | None = None
) -> ResultadoRetomada:
    """Reprocessa material preso em ``processando`` e desiste do que passou do prazo.

    A desistência vem primeiro: assim, na mesma passada, o material perdido já
    sai da fila de retomada e entra na de aviso, em vez de ganhar mais uma
    tentativa antes de morrer.

    Falha de um material (crawler, provedor, banco) é registrada, a transação é
    desfeita e o laço segue. A reserva já está commitada, então o material fica
    com uma tentativa a mais no rótulo e volta na passada seguinte — até o prazo
    de desistência acabar com a história.
    """
    deps = deps or DependenciasMaterial()
    agora = com_fuso(deps.agora())

    desistidos = 0
    for material_id in await materiais_perdidos(session, agora):
        try:
            if await _desistir_de_um(session, material_id):
                desistidos += 1
        except Exception:
            await session.rollback()
            log.exception("Falha ao desistir do material %s; seguindo com os demais.", material_id)

    reprocessados = 0
    for material_id in await materiais_travados(session, agora):
        try:
            if await _retomar_um(session, material_id, deps):
                reprocessados += 1
        except Exception:
            await session.rollback()
            log.exception("Falha ao retomar o material %s; seguindo com os demais.", material_id)

    return ResultadoRetomada(reprocessados=reprocessados, desistidos=desistidos)


async def _dados_do_aviso(
    session: AsyncSession, material_id: str
) -> tuple[str, str, str | None, str] | None:
    """``(usuario_id, url, rótulo, telefone)`` de um material com erro."""
    linha = (
        await session.execute(
            select(
                MaterialContexto.usuario_id,
                MaterialContexto.url_origem,
                MaterialContexto.titulo,
                Usuario.telefone_whatsapp,
            )
            .join(Usuario, Usuario.id == MaterialContexto.usuario_id)
            .where(
                MaterialContexto.id == material_id,
                MaterialContexto.status == StatusMaterial.ERRO,
            )
        )
    ).first()
    return None if linha is None else (linha[0], linha[1], linha[2], linha[3])


async def _avisar_um(session: AsyncSession, material_id: str, enviar: EnviadorAviso) -> bool:
    """Reserva o aviso e o entrega. Nesta ordem — ver a nota sobre duplicidade."""
    dados = await _dados_do_aviso(session, material_id)
    if dados is None:
        return False
    usuario_id, url, rotulo, telefone = dados
    if not aviso_pendente(rotulo):
        return False
    motivo = motivo_do_rotulo(rotulo)

    # Reserva ANTES de enviar, e commitada: é o mesmo trato do disparo de sessões
    # (ver `_disparar_uma`). Se o envio falhar, o aluno fica sem o aviso e o log
    # registra; a alternativa — marcar depois — reenviaria o aviso a cada minuto
    # sempre que a Meta devolvesse erro, e mandar quatro vezes "não consegui ler
    # seu link" é pior que não mandar.
    if not await _trocar_rotulo(
        session,
        material_id,
        de=rotulo,
        para=rotulo_erro(motivo, avisado=True),
        status=StatusMaterial.ERRO,
    ):
        log.info("Aviso do material %s já reservado por outra instância.", material_id)
        return False

    await enviar(
        AvisoMaterial(
            usuario_id=usuario_id,
            telefone=telefone,
            url=url,
            motivo=motivo,
            texto=mensagem_de_falha(motivo, url),
        )
    )
    log.info("Aluno %s avisado da falha em %s (%s).", usuario_id, url, motivo)
    return True


async def avisar_materiais_com_erro(
    session: AsyncSession, *, deps: DependenciasMaterial | None = None
) -> int:
    """Avisa o aluno de cada URL que terminou em ``erro``. Retorna quantos avisos saíram.

    O aluno que mandou o link pelo WhatsApp recebeu "Recebi o link!" e nada mais;
    sem este job, a falha viveria só no badge do dashboard. A mensagem diz o
    motivo real (site fora do ar, não é página, grande demais, robots.txt), que
    veio do rótulo gravado pelo pipeline.

    Falha de envio não derruba o lote: o erro é registrado e o próximo material
    é avisado normalmente.
    """
    deps = deps or DependenciasMaterial()
    enviar = deps.avisar
    if enviar is None:
        log.debug("Sem canal de aviso configurado; materiais com erro ficam só no dashboard.")
        return 0

    avisados = 0
    for material_id in await materiais_a_avisar(session):
        try:
            if await _avisar_um(session, material_id, enviar):
                avisados += 1
        except Exception:
            await session.rollback()
            log.exception(
                "Falha ao avisar sobre o material %s; seguindo com os demais.", material_id
            )
    return avisados
