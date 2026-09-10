"""Engine e fábrica de sessões assíncronas."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from typing import Any

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import get_settings

log = logging.getLogger(__name__)

_settings = get_settings()

engine = create_async_engine(_settings.database_url, echo=_settings.is_dev, pool_pre_ping=True)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


def _ajustar_busca_vetorial(dbapi_connection: Any, connection_record: Any) -> None:
    """Liga a varredura iterativa do pgvector em toda conexão nova.

    A busca de contexto do RAG filtra por aluno **e** ordena por distância
    (``WHERE usuario_id = ... ORDER BY vetor <=> ...``). Com um índice HNSW, o
    pgvector encontra primeiro os vizinhos mais próximos do acervo inteiro e só
    então aplica o ``WHERE`` — como cada aluno tem uma fatia pequena do total,
    a consulta pode devolver menos trechos que o pedido, ou nenhum, mesmo
    havendo material daquele aluno. É perda de resultado silenciosa, não de
    desempenho.

    ``strict_order`` faz o índice continuar buscando até completar o ``LIMIT``,
    mantendo a ordenação exata por distância. Exige pgvector >= 0.8; em versões
    anteriores o parâmetro não existe e o ``SET`` falha, então a falha é apenas
    registrada — sem ele a busca continua correta, só sujeita ao corte acima.
    """
    if dbapi_connection.__class__.__module__.startswith("sqlite"):
        return  # SQLite (testes) não tem pgvector
    try:
        cursor = dbapi_connection.cursor()
        cursor.execute("SET hnsw.iterative_scan = strict_order")
        cursor.close()
    except Exception as exc:  # noqa: BLE001 — a conexão serve mesmo sem o ajuste
        log.debug("hnsw.iterative_scan não configurado: %s", exc)


if engine.dialect.name == "postgresql":
    event.listen(engine.sync_engine, "connect", _ajustar_busca_vetorial)


async def get_session() -> AsyncIterator[AsyncSession]:
    """Dependência FastAPI: abre uma sessão por request e garante o fechamento."""
    async with SessionLocal() as session:
        yield session
