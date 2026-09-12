"""Encerramento não corta um turno pela metade (SPEC-RF01 §16, T01.29–T01.30)."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Awaitable, Callable
from types import ModuleType, SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import anyio
import pytest

from app.whatsapp.qr_client import SERVIDOR_TELEFONE, TurnosEmVoo, escutar

TELEFONE = "5567998268327"


def _evento_texto(texto: str = "I has eat lunch") -> Any:
    """Um evento de mensagem com a forma que a biblioteca entrega."""
    msg = SimpleNamespace(conversation=texto, extendedTextMessage=None, audioMessage=None)
    telefone = SimpleNamespace(User=TELEFONE, Server=SERVIDOR_TELEFONE)
    fonte = SimpleNamespace(
        IsFromMe=False, IsGroup=False, Chat=telefone, Sender=telefone, SenderAlt=None
    )
    return SimpleNamespace(Info=SimpleNamespace(ID="wamid.1", MessageSource=fonte), Message=msg)


# ------------------------------------------------------------ contagem


async def test_sem_turno_em_voo_nao_espera() -> None:
    turnos = TurnosEmVoo()

    assert turnos.ativos == 0
    with anyio.fail_after(1):
        assert await turnos.aguardar(5) is True


async def test_aguardar_espera_o_turno_terminar() -> None:
    turnos = TurnosEmVoo()
    concluiu = False

    async def turno() -> None:
        nonlocal concluiu
        async with turnos.acompanhar():
            await anyio.sleep(0.05)
            concluiu = True

    tarefa = asyncio.create_task(turno())
    await anyio.sleep(0)

    assert turnos.ativos == 1
    with anyio.fail_after(2):
        assert await turnos.aguardar(2) is True
    assert concluiu is True
    assert turnos.ativos == 0
    await tarefa


async def test_aguardar_devolve_falso_quando_estoura_o_tempo() -> None:
    """O encerramento não pode ficar preso a um turno travado."""
    turnos = TurnosEmVoo()
    liberar = anyio.Event()

    async def turno() -> None:
        async with turnos.acompanhar():
            await liberar.wait()

    tarefa = asyncio.create_task(turno())
    await anyio.sleep(0)

    with anyio.fail_after(2):
        assert await turnos.aguardar(0.01) is False
    assert turnos.ativos == 1

    liberar.set()
    await tarefa


async def test_turno_que_falha_nao_fica_contado() -> None:
    turnos = TurnosEmVoo()

    with pytest.raises(RuntimeError):
        async with turnos.acompanhar():
            raise RuntimeError("falha no meio do turno")

    assert turnos.ativos == 0
    with anyio.fail_after(1):
        assert await turnos.aguardar(5) is True


# ------------------------------------------------------------- escuta


async def test_escutar_contabiliza_o_turno_enquanto_ele_responde(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Enquanto o turno envia correção e áudio, o canal sabe que ele existe."""
    turnos = TurnosEmVoo()
    handlers: dict[str, Callable[[Any, Any], Awaitable[None]]] = {}
    entrou, liberar, ocioso, parar = (anyio.Event() for _ in range(4))

    def registrar(nome: str) -> Callable[[Callable[[Any, Any], Awaitable[None]]], None]:
        def decorar(callback: Callable[[Any, Any], Awaitable[None]]) -> None:
            handlers[nome] = callback

        return decorar

    async def processar_evento(evento: Any, deps: Any) -> None:
        entrou.set()
        await liberar.wait()

    async def idle() -> None:
        ocioso.set()
        await parar.wait()

    cliente_lib = Mock()
    cliente_lib.event = Mock(side_effect=registrar)
    cliente_lib.connect = AsyncMock()
    cliente_lib.idle = AsyncMock(side_effect=idle)

    modulo_cliente = ModuleType("neonize.aioze.client")
    monkeypatch.setattr(modulo_cliente, "NewAClient", lambda nome: cliente_lib, raising=False)
    modulo_eventos = ModuleType("neonize.aioze.events")
    for nome in ("ConnectedEv", "DisconnectedEv", "LoggedOutEv", "MessageEv"):
        monkeypatch.setattr(modulo_eventos, nome, nome, raising=False)
    monkeypatch.setitem(sys.modules, modulo_cliente.__name__, modulo_cliente)
    monkeypatch.setitem(sys.modules, modulo_eventos.__name__, modulo_eventos)
    monkeypatch.setattr("app.whatsapp.qr_client.processar_evento", processar_evento)

    canal = asyncio.create_task(escutar(Mock(), turnos=turnos))
    with anyio.fail_after(2):
        await ocioso.wait()

    turno = asyncio.create_task(handlers["MessageEv"](None, _evento_texto()))
    with anyio.fail_after(2):
        await entrou.wait()

    assert turnos.ativos == 1
    assert await turnos.aguardar(0.01) is False

    liberar.set()
    with anyio.fail_after(2):
        await turno
    assert turnos.ativos == 0

    parar.set()
    with anyio.fail_after(2):
        await canal
