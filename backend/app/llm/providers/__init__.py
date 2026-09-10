"""Adaptadores concretos de provedores de LLM."""

from app.config import Settings
from app.llm.base import EmbeddingProvider, LLMProvider
from app.llm.providers.anthropic_provider import AnthropicProvider
from app.llm.providers.deepseek_provider import DeepseekProvider
from app.llm.providers.embeddings_provider import OpenaiEmbeddingProvider
from app.llm.providers.local_embedding import LocalEmbeddingProvider
from app.llm.providers.openai_provider import (
    TIMEOUT_VALIDACAO,
    ChatCompletionsProvider,
    ChaveInvalida,
    OpenaiProvider,
    redigir,
)

#: Instância única do provedor local — o modelo é caro de carregar e deve ser
#: compartilhado por toda a aplicação (ver ``embedding_padrao`` e ``main.lifespan``).
_LOCAL: LocalEmbeddingProvider | None = None


def embedding_padrao(settings: Settings) -> EmbeddingProvider:
    """Provedor de embeddings conforme ``EMBEDDING_PROVIDER`` (ADR-005).

    - ``local`` (padrão): ``Qwen/Qwen3-Embedding-0.6B`` em CPU, singleton, sem chave.
    - ``openai``: ``text-embedding-3-small`` via API, com a chave do aluno.
    """
    global _LOCAL
    if settings.embedding_provider == "openai":
        return OpenaiEmbeddingProvider()
    if settings.embedding_provider != "local":
        raise ValueError(f"EMBEDDING_PROVIDER desconhecido: {settings.embedding_provider!r}")
    if _LOCAL is None or _LOCAL.modelo != settings.embedding_model:
        _LOCAL = LocalEmbeddingProvider(settings.embedding_model, dimensoes=settings.embedding_dims)
    return _LOCAL


def provedores_padrao() -> dict[str, LLMProvider]:
    """Mapa ``{nome: adaptador}`` pronto para o ``LLMRouter``.

    O roteador só usa os provedores para os quais o aluno cadastrou chave, então montar
    os três adaptadores aqui não custa nada (nenhum abre conexão na construção).
    """
    adaptadores: list[LLMProvider] = [OpenaiProvider(), AnthropicProvider(), DeepseekProvider()]
    return {adaptador.nome: adaptador for adaptador in adaptadores}


__all__ = [
    "TIMEOUT_VALIDACAO",
    "AnthropicProvider",
    "ChatCompletionsProvider",
    "ChaveInvalida",
    "DeepseekProvider",
    "LocalEmbeddingProvider",
    "OpenaiEmbeddingProvider",
    "embedding_padrao",
    "OpenaiProvider",
    "provedores_padrao",
    "redigir",
]
