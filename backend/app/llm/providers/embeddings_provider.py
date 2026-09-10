"""Adaptador de embeddings da OpenAI, usado pelo RAG (RF05).

Fala HTTP direto com ``POST /v1/embeddings``. Reaproveita os utilitários do adaptador de
chat da OpenAI (mesmo provedor, mesma autenticação e mesmo formato de erro).
"""

from __future__ import annotations

from typing import Any, Final

import httpx

from app.llm.base import LLMError, TipoEmbedding
from app.llm.providers.openai_provider import (
    TIMEOUT_PADRAO,
    URL_MODELOS_OPENAI,
    conferir_credencial,
    detalhe_do_erro,
)

URL_EMBEDDINGS: Final = "https://api.openai.com/v1/embeddings"

#: Modelo de embeddings: 1536 dimensões, o mais barato da família e suficiente para o RAG.
MODELO_EMBEDDING: Final = "text-embedding-3-small"

#: Dimensão dos vetores — precisa casar com a coluna ``vector(1536)`` do pgvector.
DIMENSOES: Final = 1536


class OpenaiEmbeddingProvider:
    """Adaptador de geração de embeddings para openai."""

    nome: str = "openai"
    dimensoes: int = DIMENSOES
    #: Provedor remoto: usa a chave OpenAI do aluno.
    requer_chave: bool = True
    url: str = URL_EMBEDDINGS
    modelo: str = MODELO_EMBEDDING

    def __init__(
        self,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = TIMEOUT_PADRAO,
    ) -> None:
        """``transport`` existe para testes (``httpx.MockTransport``); em produção é ``None``."""
        self._transport = transport
        self._timeout = timeout

    async def validar_chave(self, api_key: str) -> None:
        """Confere a chave em ``GET /v1/models`` — a mesma credencial do chat da OpenAI.

        Existe para o adaptador cumprir o mesmo contrato dos de chat: quem tem uma
        instância na mão consegue conferir a credencial sem saber de qual família
        de endpoint ela veio.
        """
        await conferir_credencial(
            self.nome,
            URL_MODELOS_OPENAI,
            self._cabecalhos(api_key),
            api_key=api_key,
            transport=self._transport,
        )

    async def embed(
        self,
        textos: list[str],
        *,
        api_key: str = "",
        tipo: TipoEmbedding = "documento",
    ) -> list[list[float]]:
        """Gera um vetor por texto, **na mesma ordem da entrada**.

        O modelo da OpenAI é simétrico, então ``tipo`` não altera a chamada.
        """
        if not textos:
            return []

        corpo: dict[str, Any] = {"model": self.modelo, "input": textos}
        dados = await self._postar(corpo, api_key=api_key)
        return self._normalizar(dados, esperados=len(textos))

    # ------------------------------------------------------------------ interno
    def _cabecalhos(self, api_key: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

    async def _postar(self, corpo: dict[str, Any], *, api_key: str) -> dict[str, Any]:
        """Faz o POST e devolve o JSON, traduzindo toda falha para ``LLMError``."""
        cabecalhos = self._cabecalhos(api_key)
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout, transport=self._transport
            ) as cliente:
                resposta = await cliente.post(self.url, headers=cabecalhos, json=corpo)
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
        return detalhe_do_erro(resposta, api_key)

    def _normalizar(self, dados: dict[str, Any], *, esperados: int) -> list[list[float]]:
        """Ordena os vetores por ``index`` — a API não garante a ordem de chegada."""
        itens = dados.get("data")
        if not isinstance(itens, list) or len(itens) != esperados:
            raise LLMError(self.nome, f"esperava {esperados} embeddings, veio outra quantidade")

        vetores: list[list[float] | None] = [None] * esperados
        for item in itens:
            if not isinstance(item, dict):
                raise LLMError(self.nome, "item de embedding em formato inesperado")
            indice = item.get("index")
            if (
                not isinstance(indice, int)
                or isinstance(indice, bool)
                or not 0 <= indice < esperados
            ):
                raise LLMError(self.nome, "embedding sem 'index' válido")
            bruto = item.get("embedding")
            if not isinstance(bruto, list) or len(bruto) != self.dimensoes:
                raise LLMError(self.nome, f"embedding fora das {self.dimensoes} dimensões")
            try:
                vetores[indice] = [float(valor) for valor in bruto]
            except (TypeError, ValueError) as exc:
                raise LLMError(self.nome, "embedding com valor não numérico") from exc

        if any(vetor is None for vetor in vetores):
            raise LLMError(self.nome, "resposta com 'index' repetido ou faltando")
        return [vetor for vetor in vetores if vetor is not None]
