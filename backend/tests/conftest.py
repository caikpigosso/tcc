"""Fixtures compartilhadas: dublês de LLM/RAG e relógio fixo.

Também torna a suíte hermética: o pytest importa este módulo antes de qualquer
arquivo de teste, então desligar aqui a leitura do ``.env`` garante que nenhum
teste dependa da máquina em que roda.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime, timezone

import app.config

app.config.Settings.model_config["env_file"] = None

import pytest  # noqa: E402

from app.agents.state import AgentState, estado_inicial  # noqa: E402
from app.db import AgenteEstudo  # noqa: E402
from app.llm.base import LLMError, Mensagem, Perfil, RespostaLLM  # noqa: E402

#: Agente a que pertencem as sessões dos testes. Desde a ADR-010 toda sessão
#: aponta para um agente de estudo; os testes usam o professor legado.
AGENTE_TESTE = "ag-teste"


def agente_legado(usuario_id: str, *, id_: str = AGENTE_TESTE, idioma: str = "en") -> AgenteEstudo:
    """Professor legado do aluno, equivalente ao que a migration 0007 cria."""
    return AgenteEstudo(
        id=id_,
        usuario_id=usuario_id,
        nome="Professor",
        identificador="professor",
        idioma=idioma,
    )


class LLMStub:
    """LLM roteirizado: devolve respostas na ordem em que foram enfileiradas.

    Cada item de ``roteiro`` pode ser uma string (texto) ou um dict (serializado
    como JSON). Registra todas as chamadas em ``chamadas`` para asserções.
    """

    nome = "stub"

    def __init__(self, roteiro: list[str | dict] | None = None, *, falhar: bool = False) -> None:
        self._roteiro = list(roteiro or [])
        self.chamadas: list[dict] = []
        self._falhar = falhar

    async def complete(
        self,
        mensagens: list[Mensagem],
        *,
        api_key: str = "",
        perfil: Perfil = "forte",
        json_mode: bool = False,
        temperatura: float = 0.4,
        max_tokens: int = 800,
    ) -> RespostaLLM:
        self.chamadas.append({"perfil": perfil, "json_mode": json_mode, "mensagens": mensagens})
        if self._falhar:
            raise LLMError(self.nome, "falha simulada")
        if not self._roteiro:
            raise AssertionError("LLMStub sem resposta roteirizada para esta chamada.")
        item = self._roteiro.pop(0)
        texto = json.dumps(item) if isinstance(item, dict) else item
        return RespostaLLM(texto=texto, provedor=self.nome, modelo="stub")


class RAGStub:
    def __init__(self, trechos: list[str] | None = None) -> None:
        self.trechos = trechos or []
        self.urls: list[tuple[str, str]] = []
        self.buscas: list[tuple[str, str]] = []

    async def registrar_url(self, usuario_id: str, url: str) -> str:
        self.urls.append((usuario_id, url))
        return "material-1"

    async def buscar(self, usuario_id: str, consulta: str, k: int = 4) -> list[str]:
        self.buscas.append((usuario_id, consulta))
        return self.trechos[:k]


AGORA_FIXO = datetime(2026, 9, 10, 15, 0, tzinfo=timezone.utc)


@pytest.fixture
def agora() -> Callable[[], datetime]:
    return lambda: AGORA_FIXO


@pytest.fixture
def llm_stub() -> Callable[..., LLMStub]:
    return LLMStub


@pytest.fixture
def rag_stub() -> Callable[..., RAGStub]:
    return RAGStub


@pytest.fixture
def estado() -> Callable[..., AgentState]:
    """Fábrica de estado com defaults de teste."""

    def _fazer(**kw: object) -> AgentState:
        base = dict(
            usuario_id="u-1",
            sessao_id="s-1",
            idioma_alvo="en",
            idioma_materno="pt-BR",
        )
        base.update(kw)
        return estado_inicial(**base)  # type: ignore[arg-type]

    return _fazer


def config(
    llm: object | None = None,
    rag: object | None = None,
    agora: object | None = None,
    tarefas: object | None = None,
) -> dict:
    """Monta o ``RunnableConfig`` com os serviços dublês."""
    conf: dict[str, object] = {}
    if llm is not None:
        conf["llm"] = llm
    if rag is not None:
        conf["rag"] = rag
    if agora is not None:
        conf["agora"] = agora
    if tarefas is not None:
        conf["tarefas"] = tarefas
    return {"configurable": conf}
