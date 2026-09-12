"""O turno real precisa chegar aos nós com RAG e embeddings ligados (RF05, ADR-005).

Estes testes existem por causa de um defeito que a suíte inteira deixou passar:
nenhum ponto de produção passa ``servicos=`` ao ``processar_turno``, então o
runner caía no ``ServicosTurno()`` padrão, com ``rag=None`` e ``embedding=None``.
O efeito era silencioso — ``recuperar_contexto`` devolvia contexto vazio em todo
turno e ``registrar_url`` respondia "Recebi o link!" sem indexar coisa alguma.

Os testes de nó não pegavam isso porque injetam um ``RAGService`` dublê: eles
provam que o nó usa o serviço que recebe, não que alguém o entrega.
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.runner import ServicosTurno, processar_turno
from app.config import Settings
from app.db import Usuario

# Fixtures do runner: banco em memória, aluno com chave e relógio fixo.
from tests import test_runner
from tests.test_runner import GrafoFalso, ProvedorFalso

fabrica_sessao = test_runner.fabrica_sessao
session = test_runner.session
settings = test_runner.settings
usuario = test_runner.usuario


@pytest.fixture
def servicos_de_producao(settings: Settings) -> ServicosTurno:
    """Igual ao que produção monta: só o transporte é dublê.

    ``rag`` e ``embedding`` ficam em ``None`` de propósito — é exatamente o que
    ``DependenciasWebhook()`` e ``DependenciasDisparo()`` entregam.
    """
    return ServicosTurno(
        grafo=GrafoFalso({"resposta_texto": "ok"}),
        provedores={"openai": ProvedorFalso()},
        settings=settings,
    )


def _configuravel(servicos: ServicosTurno) -> dict[str, Any]:
    grafo = servicos.grafo
    assert isinstance(grafo, GrafoFalso)
    assert grafo.configs, "o grafo não foi invocado"
    return dict(grafo.configs[-1]["configurable"])


async def test_turno_entrega_servico_de_rag_aos_nos(
    session: AsyncSession, usuario: Usuario, servicos_de_producao: ServicosTurno
) -> None:
    """Sem ``rag`` no config, ``recuperar_contexto`` devolve contexto vazio sempre."""
    await processar_turno(
        session, usuario, texto="o que dizia aquele link?", servicos=servicos_de_producao
    )
    assert _configuravel(servicos_de_producao).get("rag") is not None


async def test_turno_entrega_provedor_de_embeddings_ao_roteador(
    session: AsyncSession,
    usuario: Usuario,
    servicos_de_producao: ServicosTurno,
    settings: Settings,
) -> None:
    """Sem provedor de embeddings, ``LLMRouter.embed`` levanta em toda busca."""
    await processar_turno(
        session, usuario, texto="o que dizia aquele link?", servicos=servicos_de_producao
    )
    roteador = _configuravel(servicos_de_producao)["llm"]
    assert roteador.dimensoes_embedding == settings.embedding_dims


async def test_servico_injetado_tem_prioridade_sobre_o_padrao(
    session: AsyncSession, usuario: Usuario, settings: Settings
) -> None:
    """Quem injeta um RAG (testes, e futuramente o roteador por agente) manda."""
    dublê = object()
    servicos = ServicosTurno(
        grafo=GrafoFalso({"resposta_texto": "ok"}),
        provedores={"openai": ProvedorFalso()},
        settings=settings,
        rag=dublê,  # type: ignore[arg-type]
    )
    await processar_turno(session, usuario, texto="oi", servicos=servicos)
    assert _configuravel(servicos)["rag"] is dublê


async def test_sem_rag_o_no_de_material_nao_promete_leitura() -> None:
    """Prometer "vou ler" sem serviço de RAG é mentir para o aluno.

    Vale para a configuração quebrada (sem embeddings): melhor dizer que não deu
    do que confirmar um trabalho que ninguém vai executar.
    """
    from app.agents.nodes.materials import MSG_CONFIRMACAO, registrar_url

    saida = await registrar_url(
        {"usuario_id": "u-1", "url_enviada": "https://exemplo.com/artigo"},  # type: ignore[arg-type]
        {"configurable": {}},
    )
    assert saida["resposta_texto"] != MSG_CONFIRMACAO
