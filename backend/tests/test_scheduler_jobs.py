"""Disparo proativo das sessões agendadas (SPEC-RF04 T04.3, T04.4).

Banco SQLite em memória; grafo e cliente de WhatsApp são dublês.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.agents.runner import ServicosTurno
from app.agents.state import Resposta
from app.config import Settings
from app.crypto import TokenCipher
from app.db import Base, ConfiguracaoAPI, Mensagem, Remetente, SessaoEstudo, StatusSessao, Usuario
from app.scheduler import (
    DependenciasDisparo,
    disparar_sessoes_pendentes,
    proxima_ocorrencia,
    sessoes_pendentes,
)
from tests.conftest import AGENTE_TESTE, agente_legado
from tests.test_runner import AGORA, ClienteFalso, GrafoFalso, ProvedorFalso


# ------------------------------------------------------------------------ fixtures
@pytest.fixture
def settings() -> Settings:
    return Settings(_env_file=None)


@pytest_asyncio.fixture
async def session(settings: Settings) -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    fabrica = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    async with fabrica() as s:
        yield s
    await engine.dispose()


@pytest_asyncio.fixture
async def aluno(session: AsyncSession, settings: Settings) -> Usuario:
    u = Usuario(
        id="u-1",
        nome="Aluno de Teste",
        telefone_whatsapp="+5567999998888",
        email="aluno@exemplo.test",
        senha_hash="hash",
        idioma_alvo="en",
        idioma_materno="pt-BR",
        fuso_horario="America/Campo_Grande",
    )
    session.add(u)
    session.add(agente_legado(u.id))
    await session.flush()
    cipher = TokenCipher(settings.master_key)
    session.add(
        ConfiguracaoAPI(usuario_id=u.id, token_openai_criptografado=cipher.encrypt("sk-t", u.id))
    )
    await session.commit()
    return u


@pytest.fixture
def montar_deps(settings: Settings) -> Callable[..., DependenciasDisparo]:
    def _fazer(
        grafo: Any | None = None, cliente: ClienteFalso | None = None, agora: datetime = AGORA
    ) -> DependenciasDisparo:
        return DependenciasDisparo(
            cliente=cliente or ClienteFalso(),
            servicos=ServicosTurno(
                grafo=grafo
                or GrafoFalso({"respostas": [Resposta(tipo="texto", texto="Ready to practice?")]}),
                provedores={"openai": ProvedorFalso()},
                settings=settings,
                agora=lambda: agora,
            ),
            agora=lambda: agora,
        )

    return _fazer


def _pendente(
    usuario_id: str, quando: datetime, *, id_: str, recorrencia: str | None = None
) -> SessaoEstudo:
    return SessaoEstudo(
        agente_id=AGENTE_TESTE,
        id=id_,
        usuario_id=usuario_id,
        data_agendada=quando,
        status=StatusSessao.PENDENTE,
        topico_contexto="viagens",
        recorrencia=recorrencia,
    )


async def _contar(session: AsyncSession, modelo: Any, **filtros: Any) -> int:
    stmt = select(func.count()).select_from(modelo)
    for coluna, valor in filtros.items():
        stmt = stmt.where(getattr(modelo, coluna) == valor)
    return int(await session.scalar(stmt) or 0)


# ----------------------------------------------------------------------- consulta
async def test_sessoes_pendentes_filtra_por_status_e_data(
    session: AsyncSession, aluno: Usuario
) -> None:
    session.add_all(
        [
            _pendente(aluno.id, AGORA - timedelta(minutes=5), id_="s-vencida"),
            _pendente(aluno.id, AGORA + timedelta(hours=2), id_="s-futura"),
            SessaoEstudo(
                agente_id=AGENTE_TESTE,
                id="s-cancelada",
                usuario_id=aluno.id,
                data_agendada=AGORA - timedelta(hours=1),
                status=StatusSessao.CANCELADA,
            ),
        ]
    )
    await session.commit()

    encontradas = await sessoes_pendentes(session, AGORA)
    assert [s.id for s in encontradas] == ["s-vencida"]


# ------------------------------------------------------------------------ disparo
async def test_sessao_vencida_dispara_e_vira_em_andamento(
    session: AsyncSession,
    aluno: Usuario,
    montar_deps: Callable[..., DependenciasDisparo],
) -> None:
    session.add(_pendente(aluno.id, AGORA - timedelta(minutes=1), id_="s-1"))
    await session.commit()

    grafo = GrafoFalso({"respostas": [Resposta(tipo="texto", texto="Hi! Ready?")]})
    cliente = ClienteFalso()
    total = await disparar_sessoes_pendentes(
        session, deps=montar_deps(grafo=grafo, cliente=cliente)
    )

    assert total == 1
    sessao = await session.get(SessaoEstudo, "s-1")
    assert sessao is not None and sessao.status is StatusSessao.EM_ANDAMENTO
    assert grafo.estados[0]["modo"] == "proativo"
    assert grafo.estados[0]["sessao_id"] == "s-1"
    assert cliente.textos == [("+5567999998888", "Hi! Ready?")]
    # A saudação entra no histórico como mensagem do agente.
    assert await _contar(session, Mensagem, remetente=Remetente.AGENTE) == 1
    assert await _contar(session, Mensagem, remetente=Remetente.ALUNO) == 0


async def test_sessao_futura_nao_dispara(
    session: AsyncSession, aluno: Usuario, montar_deps: Callable[..., DependenciasDisparo]
) -> None:
    session.add(_pendente(aluno.id, AGORA + timedelta(hours=1), id_="s-futura"))
    await session.commit()

    cliente = ClienteFalso()
    total = await disparar_sessoes_pendentes(session, deps=montar_deps(cliente=cliente))

    assert total == 0
    sessao = await session.get(SessaoEstudo, "s-futura")
    assert sessao is not None and sessao.status is StatusSessao.PENDENTE
    assert cliente.textos == []


async def test_segunda_execucao_nao_dispara_de_novo(
    session: AsyncSession, aluno: Usuario, montar_deps: Callable[..., DependenciasDisparo]
) -> None:
    """T04.4: duas passadas do job não chamam o aluno duas vezes."""
    session.add(_pendente(aluno.id, AGORA - timedelta(minutes=1), id_="s-1"))
    await session.commit()

    cliente = ClienteFalso()
    grafo = GrafoFalso(
        {"respostas": [Resposta(tipo="texto", texto="Primeira")]},
        {"respostas": [Resposta(tipo="texto", texto="Segunda")]},
    )
    deps = montar_deps(grafo=grafo, cliente=cliente)

    assert await disparar_sessoes_pendentes(session, deps=deps) == 1
    assert await disparar_sessoes_pendentes(session, deps=deps) == 0
    assert [texto for _, texto in cliente.textos] == ["Primeira"]


async def test_falha_em_uma_sessao_nao_impede_as_outras(
    session: AsyncSession,
    aluno: Usuario,
    settings: Settings,
    montar_deps: Callable[..., DependenciasDisparo],
) -> None:
    session.add_all(
        [
            _pendente(aluno.id, AGORA - timedelta(minutes=5), id_="s-quebra"),
            _pendente(aluno.id, AGORA - timedelta(minutes=1), id_="s-ok"),
        ]
    )
    await session.commit()

    class GrafoInstavel:
        """Falha na primeira invocação e responde na segunda."""

        def __init__(self) -> None:
            self.invocacoes = 0

        async def ainvoke(self, estado: dict[str, Any], config: Any = None) -> dict[str, Any]:
            self.invocacoes += 1
            if self.invocacoes == 1:
                raise RuntimeError("provedor fora do ar")
            return {**estado, "respostas": [Resposta(tipo="texto", texto="Segunda sessão")]}

    cliente = ClienteFalso()
    total = await disparar_sessoes_pendentes(
        session, deps=montar_deps(grafo=GrafoInstavel(), cliente=cliente)
    )

    assert total == 1
    assert [texto for _, texto in cliente.textos] == ["Segunda sessão"]
    quebrada = await session.get(SessaoEstudo, "s-quebra")
    ok = await session.get(SessaoEstudo, "s-ok")
    assert quebrada is not None and quebrada.status is StatusSessao.EM_ANDAMENTO
    assert ok is not None and ok.status is StatusSessao.EM_ANDAMENTO


async def test_falha_no_envio_nao_impede_as_outras(
    session: AsyncSession, aluno: Usuario, montar_deps: Callable[..., DependenciasDisparo]
) -> None:
    session.add_all(
        [
            _pendente(aluno.id, AGORA - timedelta(minutes=5), id_="s-a"),
            _pendente(aluno.id, AGORA - timedelta(minutes=1), id_="s-b"),
        ]
    )
    await session.commit()

    class ClienteInstavel(ClienteFalso):
        async def send_text(self, to: str, text: str) -> str:
            if not self.textos:
                self.textos.append((to, text))
                raise RuntimeError("WhatsApp fora do ar")
            return await super().send_text(to, text)

    cliente = ClienteInstavel()
    grafo = GrafoFalso(
        {"respostas": [Resposta(tipo="texto", texto="Sessão A")]},
        {"respostas": [Resposta(tipo="texto", texto="Sessão B")]},
    )
    total = await disparar_sessoes_pendentes(
        session, deps=montar_deps(grafo=grafo, cliente=cliente)
    )

    assert total == 1
    # A primeira falhou no envio; a segunda foi entregue mesmo assim.
    assert [texto for _, texto in cliente.textos] == ["Sessão A", "Sessão B"]


# --------------------------------------------------------------------- recorrência
async def test_recorrencia_diaria_reagenda_proxima_ocorrencia(
    session: AsyncSession, aluno: Usuario, montar_deps: Callable[..., DependenciasDisparo]
) -> None:
    session.add(
        _pendente(aluno.id, AGORA - timedelta(minutes=1), id_="s-diaria", recorrencia="diaria")
    )
    await session.commit()

    await disparar_sessoes_pendentes(session, deps=montar_deps())

    proxima = await session.scalar(
        select(SessaoEstudo).where(SessaoEstudo.status == StatusSessao.PENDENTE)
    )
    assert proxima is not None
    assert proxima.data_agendada.replace(tzinfo=timezone.utc) == (
        AGORA - timedelta(minutes=1) + timedelta(days=1)
    )
    assert proxima.recorrencia == "diaria"
    assert proxima.topico_contexto == "viagens"


async def test_sessao_sem_recorrencia_nao_reagenda(
    session: AsyncSession, aluno: Usuario, montar_deps: Callable[..., DependenciasDisparo]
) -> None:
    session.add(_pendente(aluno.id, AGORA - timedelta(minutes=1), id_="s-unica"))
    await session.commit()

    await disparar_sessoes_pendentes(session, deps=montar_deps())

    assert await _contar(session, SessaoEstudo, status=StatusSessao.PENDENTE) == 0


def test_proxima_ocorrencia_respeita_o_fuso_do_aluno() -> None:
    fuso = "America/Campo_Grande"
    base = datetime(2026, 9, 10, 19, 0, tzinfo=ZoneInfo(fuso))
    agora = base + timedelta(minutes=1)

    proxima = proxima_ocorrencia(base, "diaria", fuso=fuso, agora=agora)
    assert proxima is not None
    # A hora do relógio de parede do aluno é preservada.
    assert proxima.astimezone(ZoneInfo(fuso)).hour == 19
    assert proxima.astimezone(ZoneInfo(fuso)).day == 11

    semanal = proxima_ocorrencia(base, "semanal", fuso=fuso, agora=agora)
    assert semanal is not None
    assert semanal.astimezone(ZoneInfo(fuso)).day == 17


def test_proxima_ocorrencia_avanca_ate_passar_de_agora() -> None:
    fuso = "America/Campo_Grande"
    base = datetime(2026, 9, 1, 19, 0, tzinfo=ZoneInfo(fuso))
    agora = datetime(2026, 9, 10, 12, 0, tzinfo=ZoneInfo(fuso))

    proxima = proxima_ocorrencia(base, "diaria", fuso=fuso, agora=agora)
    assert proxima is not None and proxima > agora
    assert proxima.astimezone(ZoneInfo(fuso)).day == 10


def test_proxima_ocorrencia_sem_recorrencia_e_com_fuso_invalido() -> None:
    base = datetime(2026, 9, 10, 19, 0, tzinfo=timezone.utc)
    assert proxima_ocorrencia(base, None, fuso="UTC", agora=base) is None
    assert proxima_ocorrencia(base, "mensal", fuso="UTC", agora=base) is None
    # Fuso desconhecido degrada para UTC em vez de estourar.
    caiu_para_utc = proxima_ocorrencia(base, "diaria", fuso="Marte/Olympus", agora=base)
    assert caiu_para_utc == base + timedelta(days=1)
