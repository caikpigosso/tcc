"""Jobs periódicos (RF04). Disparo real na Fase 4."""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import SessaoEstudo, StatusSessao

log = logging.getLogger(__name__)


async def sessoes_pendentes(session: AsyncSession, agora: datetime | None = None) -> list[SessaoEstudo]:
    """Sessões com ``status='pendente'`` e ``data_agendada <= agora``."""
    agora = agora or datetime.now(timezone.utc)
    stmt = (
        select(SessaoEstudo)
        .where(SessaoEstudo.status == StatusSessao.PENDENTE)
        .where(SessaoEstudo.data_agendada <= agora)
        .order_by(SessaoEstudo.data_agendada)
    )
    return list((await session.scalars(stmt)).all())


async def disparar_sessoes_pendentes(session: AsyncSession) -> int:
    """Marca como em andamento e dispara o grafo em modo proativo. Retorna quantas disparou."""
    pendentes = await sessoes_pendentes(session)
    for s in pendentes:
        s.status = StatusSessao.EM_ANDAMENTO
        # TODO Fase 4: montar estado proativo, invocar grafo, enviar via WhatsAppClient.
        log.info("Sessão %s marcada como em andamento (disparo proativo).", s.id)
    await session.commit()
    return len(pendentes)
