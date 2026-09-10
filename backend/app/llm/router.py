"""Roteador multi-LLM: escolhe provedor por perfil e faz fallback em falha (RNF02).

O roteador não conhece SDKs. Recebe um mapa ``provedores`` (nome -> LLMProvider)
e um mapa ``chaves`` (nome -> api_key em claro, já descriptografada para este request).
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence

from app.llm.base import (
    EmbeddingProvider,
    LLMError,
    LLMProvider,
    Mensagem,
    Perfil,
    RespostaLLM,
    TipoEmbedding,
)
from app.observabilidade import registrar_llm_no_turno

log = logging.getLogger(__name__)


class SemProvedorDisponivel(Exception):
    """Nenhum provedor com chave cadastrada para o perfil pedido."""


class LLMRouter:
    """Seleciona o provedor conforme perfil e preferência; tenta o próximo em falha."""

    def __init__(
        self,
        provedores: Mapping[str, LLMProvider],
        chaves: Mapping[str, str],
        *,
        preferencia_rapido: Sequence[str],
        preferencia_forte: Sequence[str],
        embedding: EmbeddingProvider | None = None,
    ) -> None:
        self._provedores = dict(provedores)
        self._chaves = {k: v for k, v in chaves.items() if v}
        self._pref = {"rapido": list(preferencia_rapido), "forte": list(preferencia_forte)}
        self._embedding = embedding

    # ------------------------------------------------------------------ util
    def candidatos(self, perfil: Perfil) -> list[str]:
        """Provedores na ordem de preferência que têm chave E adaptador."""
        ordem = self._pref.get(perfil, [])
        base = [p for p in ordem if p in self._chaves and p in self._provedores]
        # Provedores com chave mas fora da lista de preferência entram no fim.
        extras = [p for p in self._chaves if p in self._provedores and p not in base]
        return base + extras

    # -------------------------------------------------------------- complete
    async def complete(
        self,
        mensagens: list[Mensagem],
        *,
        perfil: Perfil = "forte",
        json_mode: bool = False,
        temperatura: float = 0.4,
        max_tokens: int = 800,
    ) -> RespostaLLM:
        """Executa a completion no primeiro provedor que responder."""
        candidatos = self.candidatos(perfil)
        if not candidatos:
            raise SemProvedorDisponivel(f"Nenhum provedor com chave para o perfil '{perfil}'.")

        ultimo_erro: LLMError | None = None
        for posicao, nome in enumerate(candidatos):
            prov = self._provedores[nome]
            try:
                resposta = await prov.complete(
                    mensagens,
                    api_key=self._chaves[nome],
                    perfil=perfil,
                    json_mode=json_mode,
                    temperatura=temperatura,
                    max_tokens=max_tokens,
                )
                # Anota quem respondeu e a que custo. Fora de um turno é no-op.
                registrar_llm_no_turno(
                    provedor=nome,
                    tokens_entrada=resposta.tokens_entrada,
                    tokens_saida=resposta.tokens_saida,
                    fallback=posicao > 0,
                )
                return resposta
            except LLMError as exc:
                ultimo_erro = exc
                log.warning("Provedor %s falhou (%s); tentando próximo.", nome, exc)
        assert ultimo_erro is not None
        raise ultimo_erro

    # ----------------------------------------------------------------- embed
    async def embed(
        self, textos: list[str], *, tipo: TipoEmbedding = "documento"
    ) -> list[list[float]]:
        """Gera embeddings com o provedor configurado.

        Provedores locais (``requer_chave=False``) não dependem de chave do aluno.
        """
        if self._embedding is None:
            raise SemProvedorDisponivel("Nenhum provedor de embeddings configurado.")
        if not getattr(self._embedding, "requer_chave", True):
            return await self._embedding.embed(textos, tipo=tipo)
        chave = self._chaves.get(self._embedding.nome)
        if not chave:
            raise SemProvedorDisponivel(
                f"Sem chave para o provedor de embeddings '{self._embedding.nome}'."
            )
        return await self._embedding.embed(textos, api_key=chave, tipo=tipo)

    @property
    def dimensoes_embedding(self) -> int | None:
        """Dimensão dos vetores do provedor de embeddings (``None`` se não houver)."""
        return None if self._embedding is None else self._embedding.dimensoes
