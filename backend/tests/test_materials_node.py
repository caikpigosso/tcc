"""Nó ``registrar_url`` (RF05 T05.1/§5): confirmação imediata, indexação depois.

Nenhum teste espera por tempo: as tarefas em segundo plano são drenadas com
``TarefasAsyncio.aguardar()`` e o dublê que trava a indexação só destrava quando
o teste manda. O ``wait_for`` é rede de segurança — se o nó voltar a esperar a
indexação, o teste falha com erro claro em vez de travar a suíte.
"""

from __future__ import annotations

import asyncio
import gc
import logging
from collections.abc import Callable
from typing import Any

from app.agents.nodes.materials import MSG_CONFIRMACAO, MSG_SEM_RAG, MSG_SEM_URL, registrar_url
from app.agents.services import TarefasAsyncio, servicos, tarefas_padrao
from app.agents.state import AgentState
from tests.conftest import RAGStub, config

URL = "https://exemplo.com/artigo"

# Teto de segurança: o nó deve responder em microssegundos.
LIMITE = 5.0


def config_com(rag: object | None = None, tarefas: object | None = None) -> dict:
    """``config()`` do conftest mais a chave ``tarefas`` (que ele ainda não conhece)."""
    conf = config(rag=rag)
    if tarefas is not None:
        conf["configurable"]["tarefas"] = tarefas
    return conf


def com_url(estado: Callable[..., AgentState], url: str = URL) -> AgentState:
    """Estado como o nó o recebe: ``url_enviada`` já preenchida pela intenção."""
    state = estado(mensagem_texto=url)
    state["url_enviada"] = url
    return state


class RAGBloqueante:
    """RAG que trava a indexação até o teste liberar — sem rede, sem relógio."""

    def __init__(self) -> None:
        self.liberado = asyncio.Event()
        self.chamadas: list[tuple[str, str]] = []
        self.concluidas = 0

    async def registrar_url(self, usuario_id: str, url: str) -> str:
        self.chamadas.append((usuario_id, url))
        await self.liberado.wait()
        self.concluidas += 1
        return "material-1"

    async def buscar(self, usuario_id: str, consulta: str, k: int = 4) -> list[str]:
        return []


class RAGQuebrado:
    """RAG que estoura: simula uma falha inesperada dentro da indexação."""

    def __init__(self) -> None:
        self.chamadas: list[tuple[str, str]] = []

    async def registrar_url(self, usuario_id: str, url: str) -> str:
        self.chamadas.append((usuario_id, url))
        raise RuntimeError("crawler fora do ar")

    async def buscar(self, usuario_id: str, consulta: str, k: int = 4) -> list[str]:
        return []


# ------------------------------------------------------- confirmação imediata
async def test_confirma_antes_de_a_indexacao_terminar(estado) -> None:
    """A resposta volta com a indexação ainda pendurada no meio do caminho."""
    rag = RAGBloqueante()
    executor = TarefasAsyncio()

    saida = await asyncio.wait_for(
        registrar_url(com_url(estado), config_com(rag=rag, tarefas=executor)), LIMITE
    )

    # Se o nó ainda esperasse a indexação, este ponto seria inalcançável: o
    # dublê só destrava no `set()` abaixo.
    assert saida == {"resposta_texto": MSG_CONFIRMACAO}
    assert rag.concluidas == 0

    rag.liberado.set()
    await executor.aguardar()
    assert rag.concluidas == 1


async def test_indexacao_dispara_com_usuario_e_url(estado) -> None:
    rag = RAGStub()
    executor = TarefasAsyncio()

    saida = await registrar_url(com_url(estado), config_com(rag=rag, tarefas=executor))

    assert saida == {"resposta_texto": MSG_CONFIRMACAO}
    await executor.aguardar()
    assert rag.urls == [("u-1", URL)]


async def test_tarefa_sobrevive_ao_coletor_de_lixo(estado) -> None:
    """Sem referência forte, o coletor poderia matar a indexação no meio."""
    rag = RAGBloqueante()
    executor = TarefasAsyncio()

    await registrar_url(com_url(estado), config_com(rag=rag, tarefas=executor))
    gc.collect()

    assert len(executor.pendentes) == 1
    rag.liberado.set()
    await executor.aguardar()
    assert rag.concluidas == 1
    assert not executor.pendentes


# --------------------------------------------------------------------- falhas
async def test_falha_na_indexacao_nao_chega_ao_aluno(estado, caplog) -> None:
    """Erro na indexação vira log; a conversa segue como se nada tivesse havido."""
    rag = RAGQuebrado()
    executor = TarefasAsyncio()

    with caplog.at_level(logging.ERROR, logger="app.agents.services"):
        saida = await registrar_url(com_url(estado), config_com(rag=rag, tarefas=executor))
        await executor.aguardar()  # não levanta a exceção da tarefa

    assert saida == {"resposta_texto": MSG_CONFIRMACAO}
    assert rag.chamadas == [("u-1", URL)]
    assert not executor.pendentes
    registros = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert len(registros) == 1
    assert "registrar_url:u-1" in registros[0].getMessage()


async def test_tarefa_cancelada_nao_vira_erro(estado, caplog) -> None:
    """Cancelamento (encerramento do processo) não é falha: nada de log de erro."""
    rag = RAGBloqueante()
    executor = TarefasAsyncio()

    with caplog.at_level(logging.ERROR, logger="app.agents.services"):
        await registrar_url(com_url(estado), config_com(rag=rag, tarefas=executor))
        for tarefa in executor.pendentes:
            tarefa.cancel()
        await executor.aguardar()

    assert rag.concluidas == 0
    assert [r for r in caplog.records if r.levelno >= logging.ERROR] == []


def test_submeter_fora_do_event_loop_nao_quebra(caplog) -> None:
    """Uso indevido (sem loop) descarta a tarefa com aviso, sem estourar."""
    executor = TarefasAsyncio()
    rag = RAGStub()

    with caplog.at_level(logging.WARNING, logger="app.agents.services"):
        executor.submeter(lambda: rag.registrar_url("u-1", URL), nome="registrar_url:u-1")

    assert not executor.pendentes
    assert rag.urls == []
    assert "descartada" in caplog.text


# ------------------------------------------------------------ caminhos vazios
async def test_sem_url_pede_o_link_e_nao_dispara_nada(estado) -> None:
    rag = RAGStub()
    executor = TarefasAsyncio()

    saida = await registrar_url(
        estado(mensagem_texto="me manda um exercício"), config_com(rag=rag, tarefas=executor)
    )

    assert saida == {"resposta_texto": MSG_SEM_URL}
    assert not executor.pendentes
    await executor.aguardar()
    assert rag.urls == []


async def test_sem_servico_de_rag_avisa_em_vez_de_prometer(estado) -> None:
    """Confirmar a leitura sem ter quem indexe é prometer o que não vai acontecer.

    Em produção o runner sempre monta o serviço; cair aqui significa configuração
    quebrada, e nesse caso o aluno precisa saber que o link não foi guardado.
    """
    assert await registrar_url(com_url(estado), config()) == {"resposta_texto": MSG_SEM_RAG}
    assert await registrar_url(com_url(estado), None) == {"resposta_texto": MSG_SEM_RAG}


# ------------------------------------------------------------ executor padrão
async def test_sem_executor_injetado_usa_o_padrao(estado) -> None:
    """Sem ``tarefas`` no config o nó continua respondendo na hora e indexando."""
    rag = RAGStub()

    saida = await registrar_url(com_url(estado), config(rag=rag))

    assert saida == {"resposta_texto": MSG_CONFIRMACAO}
    await tarefas_padrao().aguardar()
    assert rag.urls == [("u-1", URL)]


def test_servicos_extrai_o_executor_de_tarefas() -> None:
    executor = TarefasAsyncio()
    extraidos: Any = servicos(config_com(rag=RAGStub(), tarefas=executor))
    assert extraidos["tarefas"] is executor


def test_servicos_sem_executor_nao_quebra() -> None:
    assert "tarefas" not in servicos(config(rag=RAGStub()))
    assert "tarefas" not in servicos(None)
    assert "tarefas" not in servicos({"configurable": {}})
