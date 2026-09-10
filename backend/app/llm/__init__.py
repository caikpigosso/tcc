"""Camada agnóstica de LLM: contratos + roteador com fallback."""

from app.llm.base import (
    EmbeddingProvider,
    LLMError,
    LLMProvider,
    Mensagem,
    Perfil,
    Provedor,
    RespostaLLM,
    TipoEmbedding,
)
from app.llm.providers import (
    AnthropicProvider,
    DeepseekProvider,
    OpenaiEmbeddingProvider,
    OpenaiProvider,
    provedores_padrao,
)
from app.llm.router import LLMRouter, SemProvedorDisponivel

__all__ = [
    "AnthropicProvider",
    "DeepseekProvider",
    "EmbeddingProvider",
    "LLMError",
    "LLMProvider",
    "LLMRouter",
    "Mensagem",
    "OpenaiEmbeddingProvider",
    "OpenaiProvider",
    "Perfil",
    "Provedor",
    "RespostaLLM",
    "TipoEmbedding",
    "SemProvedorDisponivel",
    "provedores_padrao",
]
