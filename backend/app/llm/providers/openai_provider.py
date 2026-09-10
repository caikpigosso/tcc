"""Adaptador da API de chat completions da OpenAI (RNF02).

Fala HTTP direto com ``POST /v1/chat/completions`` usando ``httpx``: o SDK oficial é
dependência opcional e o formato de requisição/resposta é o mesmo adotado pela DeepSeek,
então a classe base :class:`ChatCompletionsProvider` atende os dois provedores.
"""

from __future__ import annotations

import re
from typing import Any, Final

import httpx

from app.llm.base import LLMError, Mensagem, Perfil, RespostaLLM

URL_OPENAI: Final = "https://api.openai.com/v1/chat/completions"

#: Perfil -> modelo. ``rapido`` é o modelo barato/veloz (classificar intenção, extrair
#: agendamento) e ``forte`` o mais capaz (detectar erro, responder, traduzir).
MODELOS_OPENAI: Final[dict[str, str]] = {
    "rapido": "gpt-4o-mini",
    "forte": "gpt-4o",
}

#: Timeout total da chamada HTTP, em segundos.
TIMEOUT_PADRAO: Final = 60.0

#: Tamanho máximo do detalhe de erro repassado ao roteador.
LIMITE_DETALHE: Final = 200

#: Formato aproximado de chaves de API (``sk-...``), redigido de qualquer mensagem de erro.
_SEGREDO = re.compile(r"sk-[A-Za-z0-9_-]{8,}")


def redigir(texto: str, api_key: str) -> str:
    """Remove a chave do aluno (e qualquer coisa com cara de chave) de um texto."""
    limpo = texto.replace(api_key, "***") if api_key else texto
    return _SEGREDO.sub("***", limpo)


def inteiro(valor: object) -> int:
    """Converte contagem de tokens vinda do JSON para ``int``, tolerando ausência/lixo."""
    if isinstance(valor, bool):
        return 0
    if isinstance(valor, int):
        return valor
    if isinstance(valor, float):
        return int(valor)
    return 0


class ChatCompletionsProvider:
    """Base para provedores que expõem o formato ``/chat/completions`` da OpenAI.

    Subclasses só precisam trocar ``nome``, ``url`` e ``modelos``.
    """

    nome: str = "openai"
    url: str = URL_OPENAI
    modelos: dict[str, str] = MODELOS_OPENAI

    def __init__(
        self,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = TIMEOUT_PADRAO,
    ) -> None:
        """``transport`` existe para testes (``httpx.MockTransport``); em produção é ``None``."""
        self._transport = transport
        self._timeout = timeout

    # ------------------------------------------------------------------ público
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
        """Executa uma chat completion e devolve a resposta normalizada."""
        modelo = self.modelo_para(perfil)
        corpo: dict[str, Any] = {
            "model": modelo,
            "messages": [{"role": m.papel, "content": m.conteudo} for m in mensagens],
            "temperature": temperatura,
            "max_tokens": max_tokens,
        }
        if json_mode:
            corpo["response_format"] = {"type": "json_object"}

        dados = await self._postar(corpo, api_key=api_key)
        return self._normalizar(dados, modelo)

    def modelo_para(self, perfil: Perfil) -> str:
        """Resolve o modelo do perfil; ``embedding`` não é atendido por este adaptador."""
        modelo = self.modelos.get(perfil)
        if modelo is None:
            raise LLMError(self.nome, f"perfil '{perfil}' não tem modelo de chat mapeado")
        return modelo

    # ------------------------------------------------------------------ interno
    def _cabecalhos(self, api_key: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

    async def _postar(self, corpo: dict[str, Any], *, api_key: str) -> dict[str, Any]:
        """Faz o POST e devolve o JSON, traduzindo toda falha para ``LLMError``."""
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout, transport=self._transport
            ) as cliente:
                resposta = await cliente.post(
                    self.url, headers=self._cabecalhos(api_key), json=corpo
                )
        except httpx.TimeoutException as exc:
            raise LLMError(self.nome, f"tempo esgotado após {self._timeout:.0f}s") from exc
        except httpx.HTTPError as exc:
            raise LLMError(self.nome, f"falha de rede ({type(exc).__name__})") from exc

        if resposta.status_code >= 400:
            detalhe = self._detalhe_erro(resposta, api_key)
            raise LLMError(self.nome, f"HTTP {resposta.status_code}: {detalhe}")

        try:
            dados = resposta.json()
        except ValueError as exc:
            raise LLMError(self.nome, "resposta não é JSON válido") from exc
        if not isinstance(dados, dict):
            raise LLMError(self.nome, "resposta JSON em formato inesperado")
        return dados

    def _detalhe_erro(self, resposta: httpx.Response, api_key: str) -> str:
        """Extrai ``error.message`` do corpo de erro, sempre sem a chave do aluno."""
        mensagem = ""
        try:
            corpo = resposta.json()
        except ValueError:
            corpo = None
        if isinstance(corpo, dict):
            erro = corpo.get("error")
            if isinstance(erro, dict):
                mensagem = str(erro.get("message") or erro.get("type") or "")
            elif isinstance(erro, str):
                mensagem = erro
        if not mensagem:
            mensagem = resposta.text or "sem detalhes"
        return redigir(mensagem, api_key)[:LIMITE_DETALHE]

    def _normalizar(self, dados: dict[str, Any], modelo: str) -> RespostaLLM:
        escolhas = dados.get("choices")
        if not isinstance(escolhas, list) or not escolhas:
            raise LLMError(self.nome, "resposta sem 'choices'")
        primeira = escolhas[0]
        primeira = primeira if isinstance(primeira, dict) else {}
        mensagem = primeira.get("message")
        conteudo = mensagem.get("content") if isinstance(mensagem, dict) else None
        if not isinstance(conteudo, str) or not conteudo.strip():
            raise LLMError(self.nome, "resposta sem conteúdo de texto")

        uso = dados.get("usage")
        uso = uso if isinstance(uso, dict) else {}
        return RespostaLLM(
            texto=conteudo.strip(),
            provedor=self.nome,
            modelo=str(dados.get("model") or modelo),
            tokens_entrada=inteiro(uso.get("prompt_tokens")),
            tokens_saida=inteiro(uso.get("completion_tokens")),
            extras={"motivo_parada": primeira.get("finish_reason")},
        )


class OpenaiProvider(ChatCompletionsProvider):
    """Adaptador de chat completion para openai."""

    nome: str = "openai"
    url: str = URL_OPENAI
    modelos: dict[str, str] = MODELOS_OPENAI
