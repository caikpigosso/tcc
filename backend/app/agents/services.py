"""Contratos dos serviços que os nós recebem por injeção (``config["configurable"]``).

Os nós nunca importam implementações concretas — só estes protocolos. Isso
permite testá-los com dublês e trocar provedores sem tocar no grafo.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any, Protocol, TypedDict

from langchain_core.runnables import RunnableConfig

from app.llm.base import Mensagem, Perfil, RespostaLLM


class LLMService(Protocol):
    """Subconjunto do ``LLMRouter`` usado pelos nós."""

    async def complete(
        self,
        mensagens: list[Mensagem],
        *,
        perfil: Perfil = "forte",
        json_mode: bool = False,
        temperatura: float = 0.4,
        max_tokens: int = 800,
    ) -> RespostaLLM: ...


class RAGService(Protocol):
    """Registro e busca de materiais de contexto (RF05)."""

    async def registrar_url(self, usuario_id: str, url: str) -> str: ...

    async def buscar(self, usuario_id: str, consulta: str, k: int = 4) -> list[str]: ...


class Servicos(TypedDict, total=False):
    """Chaves esperadas em ``config["configurable"]``."""

    llm: LLMService
    rag: RAGService
    agora: Callable[[], datetime]


def servicos(config: RunnableConfig | None) -> Servicos:
    """Extrai os serviços injetados de um ``RunnableConfig``."""
    if not config:
        return Servicos()
    conf: dict[str, Any] = dict(config.get("configurable") or {})
    return Servicos(**{k: v for k, v in conf.items() if k in {"llm", "rag", "agora"}})
