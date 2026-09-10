"""Provedor de embeddings **local**, em CPU, com ``Qwen/Qwen3-Embedding-0.6B`` (ADR-005).

Roda in-process via ``sentence-transformers``. Não usa chave do aluno e nenhum texto
sai do servidor. O modelo é carregado uma única vez (é caro) — chame ``carregar()``
no lifespan da aplicação ou deixe o primeiro ``embed`` fazer isso.

Instalação: ``pip install -e ".[local-embeddings]"`` (traz ``torch`` + ``sentence-transformers``).
"""

from __future__ import annotations

import asyncio
import logging
import math
import threading
from collections.abc import Sequence
from typing import Any, Final, Protocol

from app.llm.base import LLMError, TipoEmbedding

log = logging.getLogger(__name__)

#: Modelo padrão. Apache 2.0, sem gate no Hugging Face, multilíngue (PT/EN/ES).
MODELO_PADRAO: Final = "Qwen/Qwen3-Embedding-0.6B"

#: Dimensão nativa do modelo. Ele aceita Matryoshka (32–1024) se for preciso reduzir.
DIMENSOES_PADRAO: Final = 1024

#: Nome do prompt de consulta registrado no card do modelo (``prompt_name="query"``).
#: Documentos são codificados sem prompt — é assim que o Qwen3 foi treinado.
PROMPT_CONSULTA: Final = "query"

#: Lote por chamada ao modelo. CPU: valores altos só aumentam a memória.
LOTE_PADRAO: Final = 16


class ModeloEmbedding(Protocol):
    """Subconjunto de ``sentence_transformers.SentenceTransformer`` que usamos.

    Existe para que testes injetem um dublê sem baixar o modelo real.
    """

    def encode(
        self,
        sentences: Sequence[str],
        *,
        prompt_name: str | None = None,
        batch_size: int = 32,
        normalize_embeddings: bool = True,
        convert_to_numpy: bool = True,
        show_progress_bar: bool = False,
    ) -> Any: ...


class LocalEmbeddingProvider:
    """``EmbeddingProvider`` que executa o modelo localmente."""

    nome: str = "local"
    #: Não consome chave do aluno — o roteador pula a verificação de chave.
    requer_chave: bool = False

    def __init__(
        self,
        modelo: str = MODELO_PADRAO,
        *,
        dimensoes: int = DIMENSOES_PADRAO,
        lote: int = LOTE_PADRAO,
        modelo_carregado: ModeloEmbedding | None = None,
    ) -> None:
        """``modelo_carregado`` permite injetar um dublê (testes) ou um modelo já pronto."""
        self.modelo = modelo
        self.dimensoes = dimensoes
        self._lote = lote
        self._modelo: ModeloEmbedding | None = modelo_carregado
        self._lock = threading.Lock()

    # ---------------------------------------------------------------- carga
    @property
    def carregado(self) -> bool:
        return self._modelo is not None

    def carregar(self) -> None:
        """Carrega o modelo (bloqueante; ~640 MB no primeiro uso). Idempotente."""
        if self._modelo is not None:
            return
        with self._lock:
            if self._modelo is not None:
                return
            try:
                from sentence_transformers import SentenceTransformer
            except ImportError as exc:  # pragma: no cover - depende do extra instalado
                raise LLMError(
                    self.nome,
                    "sentence-transformers não instalado; use pip install -e '.[local-embeddings]'",
                ) from exc
            log.info("Carregando modelo de embeddings %s (%d dims)…", self.modelo, self.dimensoes)
            self._modelo = SentenceTransformer(
                self.modelo, device="cpu", truncate_dim=self.dimensoes
            )
            log.info("Modelo de embeddings pronto.")

    async def carregar_async(self) -> None:
        """Versão para o lifespan: não bloqueia o event loop durante o download."""
        await asyncio.to_thread(self.carregar)

    # ---------------------------------------------------------------- embed
    async def embed(
        self,
        textos: list[str],
        *,
        api_key: str = "",
        tipo: TipoEmbedding = "documento",
    ) -> list[list[float]]:
        """Um vetor L2-normalizado por texto, na ordem de entrada.

        ``consulta`` usa a instrução de busca do modelo; ``documento`` não.
        ``api_key`` é ignorada (assinatura comum a todos os provedores).
        """
        if not textos:
            return []
        if self._modelo is None:
            await self.carregar_async()
        assert self._modelo is not None

        prompt = PROMPT_CONSULTA if tipo == "consulta" else None
        try:
            bruto = await asyncio.to_thread(
                self._modelo.encode,
                list(textos),
                prompt_name=prompt,
                batch_size=self._lote,
                normalize_embeddings=True,
                convert_to_numpy=True,
                show_progress_bar=False,
            )
        except Exception as exc:  # noqa: BLE001 - qualquer falha do modelo vira LLMError
            raise LLMError(self.nome, f"falha ao gerar embeddings ({type(exc).__name__})") from exc

        vetores = self._para_listas(bruto)
        if len(vetores) != len(textos):
            raise LLMError(self.nome, f"esperava {len(textos)} vetores, veio {len(vetores)}")
        for v in vetores:
            if len(v) != self.dimensoes:
                raise LLMError(self.nome, f"embedding fora das {self.dimensoes} dimensões")
        return vetores

    # -------------------------------------------------------------- interno
    @staticmethod
    def _para_listas(bruto: Any) -> list[list[float]]:
        """Aceita ndarray, lista de ndarray ou lista de listas."""
        if hasattr(bruto, "tolist"):
            bruto = bruto.tolist()
        saida: list[list[float]] = []
        for linha in bruto:
            if hasattr(linha, "tolist"):
                linha = linha.tolist()
            saida.append([float(x) for x in linha])
        return saida


def normalizado(vetor: Sequence[float], *, tolerancia: float = 1e-3) -> bool:
    """True se ``vetor`` tem norma L2 ≈ 1 (útil em testes e checagens)."""
    return abs(math.sqrt(sum(x * x for x in vetor)) - 1.0) <= tolerancia
