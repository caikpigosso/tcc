"""Adaptadores concretos de provedores de LLM."""

import logging

from app.config import Settings, get_settings
from app.llm.base import EmbeddingProvider, LLMProvider
from app.llm.providers.anthropic_provider import AnthropicProvider
from app.llm.providers.deepseek_provider import DeepseekProvider
from app.llm.providers.embeddings_provider import OpenaiEmbeddingProvider
from app.llm.providers.glm_provider import GlmProvider
from app.llm.providers.kimi_provider import KimiProvider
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


log = logging.getLogger(__name__)


def provedores_padrao(settings: Settings | None = None) -> dict[str, LLMProvider]:
    """Mapa ``{nome: adaptador}`` pronto para o ``LLMRouter``.

    O roteador só usa os provedores para os quais o aluno cadastrou chave, então
    montar os adaptadores aqui não custa nada (nenhum abre conexão na
    construção).

    Um provedor **sem modelo configurado** fica de fora: pedir uma geração sem
    dizer qual modelo usar só renderia um erro do servidor no meio da conversa
    do aluno. Ficar de fora o faz cair no mesmo caminho já tratado de "provedor
    indisponível", e o roteador segue para o próximo candidato.
    """
    settings = settings or get_settings()
    classes: dict[str, type[LLMProvider]] = {
        "openai": OpenaiProvider,
        "anthropic": AnthropicProvider,
        "deepseek": DeepseekProvider,
        "kimi": KimiProvider,
        "glm": GlmProvider,
    }
    disponiveis: dict[str, LLMProvider] = {}
    for nome, classe in classes.items():
        modelos = settings.modelos_de(nome)
        if not modelos:
            log.info(
                "Provedor %s sem modelo configurado (%s_MODELO_RAPIDO/_FORTE); "
                "não entra na lista de candidatos.",
                nome,
                nome.upper(),
            )
            continue
        base_url = settings.base_url_de(nome)
        disponiveis[nome] = classe(  # type: ignore[call-arg]
            modelos=modelos, **({"base_url": base_url} if base_url else {})
        )
    return disponiveis


__all__ = [
    "TIMEOUT_VALIDACAO",
    "AnthropicProvider",
    "ChatCompletionsProvider",
    "ChaveInvalida",
    "DeepseekProvider",
    "GlmProvider",
    "KimiProvider",
    "LocalEmbeddingProvider",
    "OpenaiEmbeddingProvider",
    "embedding_padrao",
    "OpenaiProvider",
    "provedores_padrao",
    "redigir",
]
