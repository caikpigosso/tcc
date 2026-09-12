"""Contexto do mesmo dia entre sessões, isolado por aluno e agente, limitado em tamanho."""

from datetime import datetime, timezone
from typing import Final
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.state import Turno
from app.db import Mensagem, Remetente, SessaoEstudo, TipoConteudo, Usuario

_MAX_MENSAGENS: Final = 60
_MAX_CARACTERES: Final = 12000


async def carregar_memoria_dia(
    session: AsyncSession, usuario: Usuario, sessao: SessaoEstudo, *, agora: datetime
) -> list[Turno]:
    """Lê outras sessões de hoje sem assumir que uma saída não confirmada foi enviada."""
    try:
        fuso = ZoneInfo(usuario.fuso_horario)
    except ZoneInfoNotFoundError:
        fuso = ZoneInfo("UTC")
    inicio = agora.astimezone(fuso).replace(hour=0, minute=0, second=0, microsecond=0)
    stmt = (
        select(Mensagem)
        .join(SessaoEstudo, SessaoEstudo.id == Mensagem.sessao_id)
        .where(
            SessaoEstudo.usuario_id == usuario.id,
            # Um professor não recebe a conversa do outro (ADR-010): sem este
            # filtro, trocar de agente carregaria a aula anterior junto.
            SessaoEstudo.agente_id == sessao.agente_id,
            Mensagem.sessao_id != sessao.id,
            Mensagem.enviada_em >= inicio.astimezone(timezone.utc),
            Mensagem.enviada_em <= agora,
            Mensagem.tipo_conteudo != TipoConteudo.CORRECAO,
            or_(
                Mensagem.remetente == Remetente.ALUNO,
                func.length(func.trim(Mensagem.whatsapp_message_id)) > 0,
            ),
        )
        .order_by(Mensagem.enviada_em.desc(), Mensagem.id.desc())
        .limit(_MAX_MENSAGENS)
    )
    memoria: list[Turno] = []
    restante = _MAX_CARACTERES
    for mensagem in await session.scalars(stmt):
        texto = (mensagem.conteudo_texto or "").strip()[:restante]
        if not texto:
            continue
        memoria.append(
            Turno(
                papel="aluno" if mensagem.remetente == Remetente.ALUNO else "agente",
                texto=texto,
                era_audio=mensagem.tipo_conteudo == TipoConteudo.AUDIO,
            )
        )
        restante -= len(texto)
        if restante == 0:
            break
    memoria.reverse()
    return memoria
