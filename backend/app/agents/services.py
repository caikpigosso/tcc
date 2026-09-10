"""Contratos dos serviços que os nós recebem por injeção (``config["configurable"]``).

Os nós nunca importam implementações concretas — só estes protocolos. Isso
permite testá-los com dublês e trocar provedores sem tocar no grafo.

A exceção deliberada é :class:`TarefasAsyncio`: um executor concreto mínimo que
serve de padrão quando ninguém injeta outro. Ele existe aqui, e não dentro de um
nó, justamente para manter os nós sem efeito colateral — o nó **submete** o
trabalho, quem o dispara e vigia é o serviço.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Coroutine
from datetime import datetime
from typing import Any, Protocol, TypedDict

from langchain_core.runnables import RunnableConfig

from app.llm.base import Mensagem, Perfil, RespostaLLM

log = logging.getLogger(__name__)


class LLMService(Protocol):
    """Subconjunto do ``LLMRouter`` usado pelos nós."""

    async def complete(
        self,
        mensagens: list[Mensagem],
        *,
        perfil: Perfil = "forte",
        json_mode: bool = False,
        temperatura: float = 0.4,
        max_tokens: int = 800,
    ) -> RespostaLLM: ...


class RAGService(Protocol):
    """Registro e busca de materiais de contexto (RF05)."""

    async def registrar_url(self, usuario_id: str, url: str) -> str: ...

    async def buscar(self, usuario_id: str, consulta: str, k: int = 4) -> list[str]: ...


#: Trabalho adiado: função sem argumentos que devolve a corrotina a executar.
#: É uma **fábrica** (e não a corrotina pronta) para que um executor que decida
#: descartar o trabalho não deixe corrotina alguma sem ``await``.
Tarefa = Callable[[], Coroutine[Any, Any, object]]


class TarefasEmSegundoPlano(Protocol):
    """Executa trabalho lento fora do caminho da resposta ao aluno.

    ``submeter`` é **síncrono e não bloqueante** de propósito: o nó que chama
    não espera o resultado nem trata o erro da tarefa — quem faz isso é o
    executor.
    """

    def submeter(self, tarefa: Tarefa, *, nome: str = "tarefa") -> None: ...


class TarefasAsyncio:
    """Executor padrão: dispara a tarefa no event loop corrente e segue adiante.

    Cuida das duas armadilhas de um ``create_task`` solto:

    1. **Referência forte** — o loop só guarda referência fraca à task; sem o
       conjunto ``_pendentes`` o coletor de lixo pode destruir a tarefa no meio
       da execução;
    2. **Exceção engolida** — sem alguém consultando ``task.exception()`` a falha
       desapareceria em silêncio. Aqui ela vira log, nunca sobe para a conversa.

    ``aguardar()`` existe para o encerramento da aplicação e para os testes
    drenarem as tarefas de forma determinística (sem espera por tempo).
    """

    def __init__(self) -> None:
        self._pendentes: set[asyncio.Task[object]] = set()

    @property
    def pendentes(self) -> frozenset[asyncio.Task[object]]:
        """Tarefas ainda em execução (leitura; a coleção interna é privada)."""
        return frozenset(self._pendentes)

    def submeter(self, tarefa: Tarefa, *, nome: str = "tarefa") -> None:
        """Agenda a tarefa e devolve o controle imediatamente."""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            # Fora de um event loop não há como executar em segundo plano. Só
            # acontece em uso indevido: os nós são corrotinas.
            log.warning("Sem event loop em execução; tarefa %s descartada.", nome)
            return
        task = asyncio.create_task(tarefa(), name=nome)
        self._pendentes.add(task)
        task.add_done_callback(self._concluida)

    async def aguardar(self) -> None:
        """Espera as tarefas pendentes terminarem. Nenhuma exceção é propagada."""
        pendentes = tuple(self._pendentes)
        while pendentes:
            await asyncio.gather(*pendentes, return_exceptions=True)
            pendentes = tuple(task for task in self._pendentes if not task.done())

    def _concluida(self, task: asyncio.Task[object]) -> None:
        """Solta a referência e registra a falha, se houve."""
        self._pendentes.discard(task)
        if task.cancelled():
            return
        erro = task.exception()
        if erro is not None:
            log.error("Tarefa em segundo plano %s falhou.", task.get_name(), exc_info=erro)


_TAREFAS_PADRAO = TarefasAsyncio()


def tarefas_padrao() -> TarefasAsyncio:
    """Executor usado quando o ``config`` não traz um ``tarefas`` injetado."""
    return _TAREFAS_PADRAO


class Servicos(TypedDict, total=False):
    """Chaves esperadas em ``config["configurable"]``."""

    llm: LLMService
    rag: RAGService
    agora: Callable[[], datetime]
    tarefas: TarefasEmSegundoPlano


def servicos(config: RunnableConfig | None) -> Servicos:
    """Extrai os serviços injetados de um ``RunnableConfig``."""
    if not config:
        return Servicos()
    conf: dict[str, Any] = dict(config.get("configurable") or {})
    out = Servicos()
    if "llm" in conf:
        out["llm"] = conf["llm"]
    if "rag" in conf:
        out["rag"] = conf["rag"]
    if "agora" in conf:
        out["agora"] = conf["agora"]
    if "tarefas" in conf:
        out["tarefas"] = conf["tarefas"]
    return out
