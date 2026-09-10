"""Camada agnóstica de LLM: contratos + roteador com fallback."""

from app.llm.base import (
    EmbeddingProvider,
    LLMError,
    LLMProvider,
    Mensagem,
    Perfil,
    Provedor,
    RespostaLLM,
)
from app.llm.router import LLMRouter, SemProvedorDisponivel

__all__ = [
    "EmbeddingProvider",
    "LLMError",
    "LLMProvider",
    "LLMRouter",
    "Mensagem",
    "Perfil",
    "Provedor",
    "RespostaLLM",
    "SemProvedorDisponivel",
]
