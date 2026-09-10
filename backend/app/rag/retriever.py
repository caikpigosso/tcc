"""Serviço de RAG sobre pgvector (RF05). Persistência real na Fase 5."""

from __future__ import annotations

from app.llm import LLMRouter


class RAGService:
    """Registra URLs e busca trechos por similaridade para um usuário."""

    def __init__(self, llm: LLMRouter) -> None:
        self._llm = llm

    async def registrar_url(self, usuario_id: str, url: str) -> str:
        """Enfileira o processamento (crawler → chunks → embeddings → banco)."""
        raise NotImplementedError("Fase 5: registrar_url")

    async def buscar(self, usuario_id: str, consulta: str, k: int = 4) -> list[str]:
        """Top-k trechos do usuário por similaridade de cosseno (limiar 0,75)."""
        raise NotImplementedError("Fase 5: buscar")
