"""Adaptador anthropic — implementação na Fase 1 (ver AGENTS.md)."""

from __future__ import annotations

from app.llm.base import LLMError, Mensagem, Perfil, RespostaLLM


class AnthropicProvider:
    """Adaptador de chat completion para anthropic."""

    nome = "anthropic"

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
        raise LLMError(self.nome, "Adaptador ainda não implementado (Fase 1).")
