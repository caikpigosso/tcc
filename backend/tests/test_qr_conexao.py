import sys
from collections.abc import Awaitable, Callable
from types import ModuleType
from unittest.mock import AsyncMock, Mock

import pytest

from app.whatsapp.qr_client import ClienteQR, escutar


@pytest.mark.parametrize("evento", ["DisconnectedEv", "LoggedOutEv"])
async def test_escuta_publica_conexao_e_desconexao_sem_mensagem(
    monkeypatch: pytest.MonkeyPatch, evento: str
) -> None:
    handlers: dict[str, Callable[[None, None], Awaitable[None]]] = {}

    def registrar(
        nome: str,
    ) -> Callable[[Callable[[None, None], Awaitable[None]]], None]:
        def decorar(callback: Callable[[None, None], Awaitable[None]]) -> None:
            handlers[nome] = callback

        return decorar

    cliente_lib = Mock()
    cliente_lib.event = Mock(side_effect=registrar)
    cliente_lib.connect = AsyncMock()

    async def eventos() -> None:
        await handlers["ConnectedEv"](None, None)
        await handlers[evento](None, None)
        await handlers["ConnectedEv"](None, None)

    cliente_lib.idle = AsyncMock(side_effect=eventos)
    modulo_cliente = ModuleType("neonize.aioze.client")
    monkeypatch.setattr(modulo_cliente, "NewAClient", lambda nome: cliente_lib, raising=False)
    modulo_eventos = ModuleType("neonize.aioze.events")
    for nome in ("ConnectedEv", "DisconnectedEv", "LoggedOutEv", "MessageEv"):
        monkeypatch.setattr(modulo_eventos, nome, nome, raising=False)
    monkeypatch.setitem(sys.modules, modulo_cliente.__name__, modulo_cliente)
    monkeypatch.setitem(sys.modules, modulo_eventos.__name__, modulo_eventos)
    deps = Mock()
    conexoes: list[ClienteQR | None] = []

    await escutar(
        deps,
        ao_conectar=conexoes.append,
        ao_desconectar=lambda: conexoes.append(None),
    )

    assert len(conexoes) == 3
    assert isinstance(conexoes[0], ClienteQR)
    assert conexoes[1] is None
    assert conexoes[2] is conexoes[0]
    deps.assert_not_called()
