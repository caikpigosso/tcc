"""Adaptador da API da DeepSeek (RNF02).

A DeepSeek publica um endpoint compatível com o ``/chat/completions`` da OpenAI — mesmo
corpo, mesmos campos de ``usage``, mesmo ``response_format`` para JSON. Por isso o
adaptador reaproveita :class:`ChatCompletionsProvider` e limita a recuperação de JSON vazio.
"""

from __future__ import annotations

import json
import logging
from dataclasses import replace
from functools import partial
from typing import Final

from app.llm.base import LLMError, Mensagem, Perfil, RespostaLLM, RespostaLLMVazia
from app.llm.providers.anthropic_provider import INSTRUCAO_JSON, extrair_objeto_json
from app.llm.providers.openai_provider import ChatCompletionsProvider

log = logging.getLogger(__name__)

BASE_DEEPSEEK: Final = "https://api.deepseek.com/v1"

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
    base_url: str = BASE_DEEPSEEK
    modelos: dict[str, str] = MODELOS_DEEPSEEK

    async def complete(
        self,
        mensagens: list[Mensagem],
        *,
        api_key: str,
        perfil: Perfil,
        json_mode: bool = False,
        temperatura: float = 0.4,
        max_tokens: int = 800,
    ) -> RespostaLLM:
        gerar = partial(
            super().complete,
            mensagens=mensagens,
            api_key=api_key,
            perfil=perfil,
            json_mode=json_mode,
            temperatura=temperatura,
            max_tokens=max_tokens,
        )
        try:
            return await gerar()
        except RespostaLLMVazia:
            if not json_mode:
                raise
            log.warning("DeepSeek retornou JSON vazio; recuperando sem response_format uma vez.")
            resposta = await gerar(
                mensagens=[Mensagem("system", INSTRUCAO_JSON), *mensagens], json_mode=False
            )
            texto = extrair_objeto_json(resposta.texto)
            if texto is None:
                raise LLMError(self.nome, "recuperação não continha objeto JSON") from None
            try:
                json.loads(texto)
            except ValueError as exc:
                raise LLMError(self.nome, "objeto JSON da recuperação é inválido") from exc
            return replace(resposta, texto=texto)
