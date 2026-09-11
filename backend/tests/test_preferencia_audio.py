"""Preferência de áudio do aluno (SPEC-RF01 §4, SPEC-RF04 §7).

Cobre o caminho inteiro do dado novo: a coluna ``usuarios.preferencia_audio``,
o contrato de ``GET/PATCH /me`` e a ponte do runner até o estado do grafo — que
é o que faz a sessão proativa sair em áudio para quem pediu.

Banco em SQLite na memória e grafo dublê: nenhum teste toca a rede.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from datetime import datetime, timezone
from typing import Annotated, Any

import pytest
import pytest_asyncio
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.agents.runner import ServicosTurno, processar_turno
from app.agents.state import Resposta
from app.api import me as rota_me
from app.auth.deps import get_current_user
from app.config import Settings
from app.crypto import TokenCipher
from app.db import (
    Base,
    ConfiguracaoAPI,
    SessaoEstudo,
    StatusSessao,
    Usuario,
    get_session,
)
from app.llm.base import RespostaLLM
from tests.conftest import AGENTE_TESTE

AGORA = datetime(2026, 9, 10, 15, 0, tzinfo=timezone.utc)
USUARIO_ID = "u-audio"


# --------------------------------------------------------------------------- dublês
class ProvedorFalso:
    """Adaptador de LLM que nunca sai da máquina."""

    nome = "openai"

    async def complete(self, mensagens: list[Any], **kw: Any) -> RespostaLLM:
        return RespostaLLM(texto="ok", provedor=self.nome, modelo="falso")


class GrafoFalso:
    """Guarda o estado recebido e devolve uma resposta fixa."""

    def __init__(self) -> None:
        self.estados: list[dict[str, Any]] = []

    async def ainvoke(self, estado: dict[str, Any], config: Any = None) -> dict[str, Any]:
        self.estados.append(dict(estado))
        return {**estado, "respostas": [Resposta(tipo="texto", texto="Hi!")]}


# ------------------------------------------------------------------------ fixtures
@pytest.fixture
def settings() -> Settings:
    return Settings(_env_file=None)


@pytest_asyncio.fixture
async def fabrica(settings: Settings) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Banco em memória com um aluno já cadastrado e um token de LLM salvo."""
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sessoes = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    cipher = TokenCipher(settings.master_key)
    async with sessoes() as sessao:
        # Sem informar `preferencia_audio`: o default do modelo é quem responde.
        sessao.add(
            Usuario(
                id=USUARIO_ID,
                nome="Aluna de Teste",
                telefone_whatsapp="+5567999990000",
                email="aluna@exemplo.com",
                senha_hash="hash",
            )
        )
        await sessao.flush()
        sessao.add(
            ConfiguracaoAPI(
                usuario_id=USUARIO_ID,
                token_openai_criptografado=cipher.encrypt("sk-token-do-aluno", USUARIO_ID),
            )
        )
        await sessao.commit()
    yield sessoes
    await engine.dispose()


@pytest_asyncio.fixture
async def session(fabrica: async_sessionmaker[AsyncSession]) -> AsyncIterator[AsyncSession]:
    async with fabrica() as s:
        yield s


@pytest_asyncio.fixture
async def usuario(session: AsyncSession) -> Usuario:
    aluno = await session.get(Usuario, USUARIO_ID)
    assert aluno is not None
    return aluno


@pytest_asyncio.fixture
async def cliente(fabrica: async_sessionmaker[AsyncSession]) -> AsyncIterator[AsyncClient]:
    """Cliente HTTP do router ``/me``, autenticado como o aluno da fixture.

    O usuário é resolvido a partir da **mesma** sessão injetada na rota: assim o
    ``PATCH`` grava de verdade, como aconteceria com o JWT em produção.
    """

    async def _sessao() -> AsyncIterator[AsyncSession]:
        async with fabrica() as s:
            yield s

    async def _usuario_atual(sessao: Annotated[AsyncSession, Depends(get_session)]) -> Usuario:
        aluno = await sessao.get(Usuario, USUARIO_ID)
        assert aluno is not None
        return aluno

    app = FastAPI()
    app.include_router(rota_me.router)
    app.dependency_overrides[get_session] = _sessao
    app.dependency_overrides[get_current_user] = _usuario_atual

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://teste") as http:
        yield http


@pytest.fixture
def servicos(settings: Settings) -> Callable[[GrafoFalso], ServicosTurno]:
    def _fazer(grafo: GrafoFalso) -> ServicosTurno:
        return ServicosTurno(
            grafo=grafo,
            provedores={"openai": ProvedorFalso()},
            settings=settings,
            agora=lambda: AGORA,
        )

    return _fazer


async def _preferencia_no_banco(fabrica: async_sessionmaker[AsyncSession]) -> bool:
    async with fabrica() as s:
        aluno = await s.get(Usuario, USUARIO_ID)
        assert aluno is not None
        return aluno.preferencia_audio


# ----------------------------------------------------------------------- modelo/API
async def test_aluno_novo_nasce_sem_preferencia_de_audio(usuario: Usuario) -> None:
    """O default do lado Python vale mesmo para quem foi criado sem o campo."""
    assert usuario.preferencia_audio is False


async def test_get_me_devolve_a_preferencia(cliente: AsyncClient) -> None:
    resp = await cliente.get("/me")

    assert resp.status_code == 200
    assert resp.json()["preferencia_audio"] is False


async def test_patch_me_liga_e_desliga_a_preferencia(
    cliente: AsyncClient, fabrica: async_sessionmaker[AsyncSession]
) -> None:
    ligou = await cliente.patch("/me", json={"preferencia_audio": True})
    assert ligou.status_code == 200
    assert ligou.json()["preferencia_audio"] is True
    assert await _preferencia_no_banco(fabrica) is True
    # A leitura seguinte (outra sessão de banco) enxerga o valor gravado.
    assert (await cliente.get("/me")).json()["preferencia_audio"] is True

    desligou = await cliente.patch("/me", json={"preferencia_audio": False})
    assert desligou.status_code == 200
    assert desligou.json()["preferencia_audio"] is False
    assert await _preferencia_no_banco(fabrica) is False


async def test_patch_de_outro_campo_nao_zera_a_preferencia(
    cliente: AsyncClient, fabrica: async_sessionmaker[AsyncSession]
) -> None:
    """``exclude_none`` só pode deixar de fora o que o cliente não mandou."""
    await cliente.patch("/me", json={"preferencia_audio": True})

    resp = await cliente.patch("/me", json={"nome": "Aluna Renomeada"})

    assert resp.status_code == 200
    assert resp.json()["nome"] == "Aluna Renomeada"
    assert resp.json()["preferencia_audio"] is True
    assert await _preferencia_no_banco(fabrica) is True


# --------------------------------------------------------------------------- runner
async def test_runner_leva_a_preferencia_do_aluno_ao_estado(
    session: AsyncSession,
    usuario: Usuario,
    servicos: Callable[[GrafoFalso], ServicosTurno],
) -> None:
    usuario.preferencia_audio = True
    await session.flush()
    grafo = GrafoFalso()

    await processar_turno(session, usuario, texto="hello", servicos=servicos(grafo))

    assert grafo.estados[0]["preferencia_audio"] is True


async def test_runner_mantem_falso_para_quem_nao_pediu_audio(
    session: AsyncSession,
    usuario: Usuario,
    servicos: Callable[[GrafoFalso], ServicosTurno],
) -> None:
    grafo = GrafoFalso()

    await processar_turno(session, usuario, texto="hello", servicos=servicos(grafo))

    assert grafo.estados[0]["preferencia_audio"] is False


async def test_sessao_proativa_respeita_a_preferencia_salva(
    session: AsyncSession,
    usuario: Usuario,
    servicos: Callable[[GrafoFalso], ServicosTurno],
) -> None:
    """RF04 §7: sem mensagem de entrada, só a preferência decide o formato."""
    usuario.preferencia_audio = True
    sessao = SessaoEstudo(
        agente_id=AGENTE_TESTE,
        usuario_id=usuario.id,
        data_agendada=AGORA,
        status=StatusSessao.EM_ANDAMENTO,
    )
    session.add(sessao)
    await session.flush()
    grafo = GrafoFalso()

    await processar_turno(
        session,
        usuario,
        texto="",
        modo="proativo",
        sessao_estudo=sessao,
        servicos=servicos(grafo),
    )

    estado = grafo.estados[0]
    assert estado["modo"] == "proativo"
    assert estado["mensagem_era_audio"] is False
    assert estado["preferencia_audio"] is True
