"""Adaptador da API da DeepSeek (RNF02).

A DeepSeek publica um endpoint compatível com o ``/chat/completions`` da OpenAI — mesmo
corpo, mesmos campos de ``usage``, mesmo ``response_format`` para JSON. Por isso o
adaptador só reaproveita :class:`ChatCompletionsProvider` trocando URL, nome e modelos.
"""

from __future__ import annotations

from typing import Final

from app.llm.providers.openai_provider import ChatCompletionsProvider

URL_DEEPSEEK: Final = "https://api.deepseek.com/v1/chat/completions"

#: Listagem de modelos (``GET /models``, também servida sob o prefixo ``/v1`` da
#: compatibilidade com a OpenAI). Só metadados: é a chamada mais barata para
#: conferir a chave do aluno antes de salvá-la.
URL_MODELOS_DEEPSEEK: Final = "https://api.deepseek.com/v1/models"

#: A DeepSeek expõe um único modelo de chat de uso geral (``deepseek-chat``). O
#: ``deepseek-reasoner`` ficou de fora do perfil ``forte`` porque não aceita
#: ``response_format`` nem ``temperature`` — e os nós do grafo pedem JSON nos dois perfis.
MODELOS_DEEPSEEK: Final[dict[str, str]] = {
    "rapido": "deepseek-chat",
    "forte": "deepseek-chat",
}


class DeepseekProvider(ChatCompletionsProvider):
    """Adaptador de chat completion para deepseek."""

    nome: str = "deepseek"
    url: str = URL_DEEPSEEK
    url_modelos: str = URL_MODELOS_DEEPSEEK
    modelos: dict[str, str] = MODELOS_DEEPSEEK
