"""Contratos abstratos para provedores de LLM e de embeddings (RNF02)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Protocol, runtime_checkable

Perfil = Literal["rapido", "forte", "embedding"]
Provedor = Literal["openai", "anthropic", "deepseek"]

#: Embeddings assimétricos: o texto indexado (``documento``) e a pergunta do aluno
#: (``consulta``) podem receber tratamento diferente pelo provedor (ADR-005).
TipoEmbedding = Literal["documento", "consulta"]


@dataclass(frozen=True)
class Mensagem:
    """Uma mensagem no formato chat (independente de provedor)."""

    papel: Literal["system", "user", "assistant"]
    conteudo: str


@dataclass
class RespostaLLM:
    """Resposta normalizada de qualquer provedor."""

    texto: str
    provedor: str
    modelo: str
    tokens_entrada: int = 0
    tokens_saida: int = 0
    extras: dict[str, object] = field(default_factory=dict)


class LLMError(Exception):
    """Falha de um provedor (rede, quota, auth). O roteador tenta o próximo."""

    def __init__(self, provedor: str, mensagem: str) -> None:
        super().__init__(f"[{provedor}] {mensagem}")
        self.provedor = provedor


class RespostaLLMVazia(LLMError):
    """Resposta HTTP válida, mas sem texto utilizável para o aluno."""


@runtime_checkable
class LLMProvider(Protocol):
    """Adaptador de um provedor de chat completion."""

    nome: str

    async def complete(
        self,
        mensagens: list[Mensagem],
        *,
        api_key: str,
        perfil: Perfil,
        json_mode: bool = False,
        temperatura: float = 0.4,
        max_tokens: int = 800,
    ) -> RespostaLLM: ...


@runtime_checkable
class EmbeddingProvider(Protocol):
    """Adaptador de geração de embeddings.

    ``requer_chave`` distingue provedores remotos (chave do aluno) do provedor
    local (modelo em CPU, sem chave). ``tipo`` permite embeddings assimétricos.
    """

    nome: str
    dimensoes: int
    requer_chave: bool

    async def embed(
        self,
        textos: list[str],
        *,
        api_key: str = "",
        tipo: TipoEmbedding = "documento",
    ) -> list[list[float]]: ...
