"""Provedor local de embeddings (ADR-005, SPEC-RF05 T05.5) — sem baixar o modelo real."""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

import pytest

from app.llm import LLMError, LLMRouter, SemProvedorDisponivel
from app.llm.providers.local_embedding import (
    DIMENSOES_PADRAO,
    MODELO_PADRAO,
    PROMPT_CONSULTA,
    LocalEmbeddingProvider,
    normalizado,
)

DIMS = 8


class ModeloFake:
    """Imita ``SentenceTransformer.encode``: registra chamadas e devolve vetores unitários."""

    def __init__(self, dims: int = DIMS, *, falhar: bool = False) -> None:
        self.dims = dims
        self.falhar = falhar
        self.chamadas: list[dict[str, Any]] = []

    def encode(
        self,
        sentences: Sequence[str],
        *,
        prompt_name: str | None = None,
        batch_size: int = 32,
        normalize_embeddings: bool = True,
        convert_to_numpy: bool = True,
        show_progress_bar: bool = False,
    ) -> list[list[float]]:
        self.chamadas.append(
            {"n": len(sentences), "prompt_name": prompt_name, "normalize": normalize_embeddings}
        )
        if self.falhar:
            raise RuntimeError("modelo quebrou")
        saida = []
        for i, _ in enumerate(sentences):
            v = [float(i + 1 + j) for j in range(self.dims)]
            norma = math.sqrt(sum(x * x for x in v))
            saida.append([x / norma for x in v])
        return saida


@pytest.fixture
def fake() -> ModeloFake:
    return ModeloFake()


@pytest.fixture
def provedor(fake: ModeloFake) -> LocalEmbeddingProvider:
    return LocalEmbeddingProvider(dimensoes=DIMS, modelo_carregado=fake)


def test_defaults_seguem_o_adr() -> None:
    p = LocalEmbeddingProvider()
    assert p.modelo == MODELO_PADRAO == "Qwen/Qwen3-Embedding-0.6B"
    assert p.dimensoes == DIMENSOES_PADRAO == 1024
    assert p.requer_chave is False
    assert p.nome == "local"
    assert not p.carregado


async def test_documento_sem_prompt_consulta_com_prompt(provedor, fake) -> None:
    await provedor.embed(["um chunk", "outro"], tipo="documento")
    await provedor.embed(["pergunta do aluno"], tipo="consulta")
    assert fake.chamadas[0]["prompt_name"] is None
    assert fake.chamadas[0]["n"] == 2
    assert fake.chamadas[1]["prompt_name"] == PROMPT_CONSULTA
    assert all(c["normalize"] for c in fake.chamadas)


async def test_saida_tem_dimensao_e_esta_normalizada(provedor) -> None:
    vetores = await provedor.embed(["a", "b", "c"])
    assert len(vetores) == 3
    assert all(len(v) == DIMS for v in vetores)
    assert all(normalizado(v) for v in vetores)
    assert all(isinstance(x, float) for v in vetores for x in v)


async def test_lista_vazia_nao_chama_modelo(provedor, fake) -> None:
    assert await provedor.embed([]) == []
    assert fake.chamadas == []


async def test_api_key_e_ignorada(provedor) -> None:
    assert len(await provedor.embed(["x"], api_key="qualquer-coisa")) == 1


async def test_dimensao_errada_vira_llm_error() -> None:
    p = LocalEmbeddingProvider(dimensoes=DIMS + 1, modelo_carregado=ModeloFake(DIMS))
    with pytest.raises(LLMError, match="dimens"):
        await p.embed(["x"])


async def test_falha_do_modelo_vira_llm_error() -> None:
    p = LocalEmbeddingProvider(dimensoes=DIMS, modelo_carregado=ModeloFake(DIMS, falhar=True))
    with pytest.raises(LLMError, match="falha ao gerar"):
        await p.embed(["x"])


def test_carregar_e_idempotente_com_modelo_injetado(provedor, fake) -> None:
    assert provedor.carregado
    provedor.carregar()  # não tenta importar sentence-transformers
    assert provedor.carregado


# ---------------------------------------------------------------- roteador (T05.6)


def _router(embedding) -> LLMRouter:
    return LLMRouter({}, {}, preferencia_rapido=[], preferencia_forte=[], embedding=embedding)


async def test_roteador_usa_local_sem_chave(provedor, fake) -> None:
    r = _router(provedor)
    vetores = await r.embed(["consulta"], tipo="consulta")
    assert len(vetores) == 1
    assert fake.chamadas[-1]["prompt_name"] == PROMPT_CONSULTA
    assert r.dimensoes_embedding == DIMS


async def test_roteador_provedor_remoto_ainda_exige_chave() -> None:
    class Remoto:
        nome = "openai"
        dimensoes = 4
        requer_chave = True

        async def embed(self, textos, *, api_key="", tipo="documento"):
            return [[1.0, 0.0, 0.0, 0.0] for _ in textos]

    with pytest.raises(SemProvedorDisponivel):
        await _router(Remoto()).embed(["x"])
