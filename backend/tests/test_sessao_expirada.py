"""Expiração de sessões paradas (SPEC-RF04 §8).

Banco SQLite em memória, relógio fixo, nenhuma rede: o job de expiração só
conversa com o banco, então não precisa de dublê de grafo nem de WhatsApp.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.db import (
    Base,
    Mensagem,
    Remetente,
    SessaoEstudo,
    StatusSessao,
    TipoConteudo,
    Usuario,
)
from app.scheduler import (
    JANELA_SEM_RESPOSTA,
    expirar_sessoes_ociosas,
    jobs,
    sessoes_atrasadas,
    sessoes_ociosas,
)
from tests.conftest import AGENTE_TESTE, agente_legado
from tests.test_runner import AGORA


# ------------------------------------------------------------------------ fixtures
@pytest_asyncio.fixture
async def session() -> AsyncIterator[AsyncSession]:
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
async def aluno(session: AsyncSession) -> Usuario:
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
    await session.commit()
    return u


# ------------------------------------------------------------------------- helpers
def _sessao(
    usuario_id: str,
    *,
    id_: str,
    status: StatusSessao,
    agendada_ha: timedelta = timedelta(hours=26),
    recorrencia: str | None = None,
) -> SessaoEstudo:
    return SessaoEstudo(
        agente_id=AGENTE_TESTE,
        id=id_,
        usuario_id=usuario_id,
        data_agendada=AGORA - agendada_ha,
        status=status,
        topico_contexto="viagens",
        recorrencia=recorrencia,
    )


def _mensagem(sessao_id: str, remetente: Remetente, ha: timedelta) -> Mensagem:
    return Mensagem(
        sessao_id=sessao_id,
        remetente=remetente,
        tipo_conteudo=TipoConteudo.TEXTO,
        conteudo_texto="oi",
        enviada_em=AGORA - ha,
    )


async def _status(session: AsyncSession, sessao_id: str) -> StatusSessao:
    sessao = await session.get(SessaoEstudo, sessao_id)
    assert sessao is not None
    await session.refresh(sessao)
    return sessao.status


async def _contar(session: AsyncSession, **filtros: Any) -> int:
    stmt = select(func.count()).select_from(SessaoEstudo)
    for coluna, valor in filtros.items():
        stmt = stmt.where(getattr(SessaoEstudo, coluna) == valor)
    return int(await session.scalar(stmt) or 0)


# ------------------------------------------------------------- sessões em andamento
async def test_sem_resposta_do_aluno_ha_25h_expira(session: AsyncSession, aluno: Usuario) -> None:
    session.add(_sessao(aluno.id, id_="s-1", status=StatusSessao.EM_ANDAMENTO))
    session.add(_mensagem("s-1", Remetente.AGENTE, timedelta(hours=26)))
    session.add(_mensagem("s-1", Remetente.ALUNO, timedelta(hours=25)))
    await session.commit()

    assert await expirar_sessoes_ociosas(session, agora=AGORA) == 1
    assert await _status(session, "s-1") is StatusSessao.EXPIRADA


async def test_resposta_recente_do_aluno_preserva_a_sessao(
    session: AsyncSession, aluno: Usuario
) -> None:
    """Conversa viva não pode ser expirada, mesmo tendo começado dias atrás."""
    session.add(
        _sessao(
            aluno.id,
            id_="s-viva",
            status=StatusSessao.EM_ANDAMENTO,
            agendada_ha=timedelta(days=3),
        )
    )
    session.add(_mensagem("s-viva", Remetente.AGENTE, timedelta(days=3)))
    session.add(_mensagem("s-viva", Remetente.ALUNO, timedelta(minutes=10)))
    await session.commit()

    assert await expirar_sessoes_ociosas(session, agora=AGORA) == 0
    assert await _status(session, "s-viva") is StatusSessao.EM_ANDAMENTO


async def test_aluno_nunca_respondeu_conta_da_primeira_fala_do_agente(
    session: AsyncSession, aluno: Usuario
) -> None:
    session.add(_sessao(aluno.id, id_="s-mudo", status=StatusSessao.EM_ANDAMENTO))
    session.add(_mensagem("s-mudo", Remetente.AGENTE, timedelta(hours=26)))
    await session.commit()

    assert await expirar_sessoes_ociosas(session, agora=AGORA) == 1
    assert await _status(session, "s-mudo") is StatusSessao.EXPIRADA


async def test_agente_falando_sozinho_nao_adia_a_expiracao(
    session: AsyncSession, aluno: Usuario
) -> None:
    """O marco é a PRIMEIRA fala do agente: insistir não reinicia o relógio."""
    session.add(_sessao(aluno.id, id_="s-insistente", status=StatusSessao.EM_ANDAMENTO))
    session.add(_mensagem("s-insistente", Remetente.AGENTE, timedelta(hours=30)))
    session.add(_mensagem("s-insistente", Remetente.AGENTE, timedelta(minutes=5)))
    await session.commit()

    assert await expirar_sessoes_ociosas(session, agora=AGORA) == 1
    assert await _status(session, "s-insistente") is StatusSessao.EXPIRADA


async def test_sessao_sem_mensagem_alguma_usa_a_data_agendada(
    session: AsyncSession, aluno: Usuario
) -> None:
    """O disparo reservou a sessão e quebrou antes de enviar: o marco é o agendamento."""
    session.add(
        _sessao(
            aluno.id,
            id_="s-orfa",
            status=StatusSessao.EM_ANDAMENTO,
            agendada_ha=timedelta(hours=25),
        )
    )
    session.add(
        _sessao(
            aluno.id,
            id_="s-recente",
            status=StatusSessao.EM_ANDAMENTO,
            agendada_ha=timedelta(hours=2),
        )
    )
    await session.commit()

    assert await expirar_sessoes_ociosas(session, agora=AGORA) == 1
    assert await _status(session, "s-orfa") is StatusSessao.EXPIRADA
    assert await _status(session, "s-recente") is StatusSessao.EM_ANDAMENTO


async def test_status_finais_antigos_nao_sao_tocados(session: AsyncSession, aluno: Usuario) -> None:
    session.add_all(
        [
            _sessao(
                aluno.id,
                id_="s-concluida",
                status=StatusSessao.CONCLUIDA,
                agendada_ha=timedelta(days=5),
            ),
            _sessao(
                aluno.id,
                id_="s-cancelada",
                status=StatusSessao.CANCELADA,
                agendada_ha=timedelta(days=5),
            ),
            _sessao(
                aluno.id,
                id_="s-expirada",
                status=StatusSessao.EXPIRADA,
                agendada_ha=timedelta(days=5),
            ),
        ]
    )
    await session.commit()

    assert await expirar_sessoes_ociosas(session, agora=AGORA) == 0
    assert await _status(session, "s-concluida") is StatusSessao.CONCLUIDA
    assert await _status(session, "s-cancelada") is StatusSessao.CANCELADA
    assert await _status(session, "s-expirada") is StatusSessao.EXPIRADA


# ------------------------------------------------------------------ limite da janela
@pytest.mark.parametrize(
    ("silencio", "expira"),
    [
        (JANELA_SEM_RESPOSTA - timedelta(minutes=1), False),
        (JANELA_SEM_RESPOSTA, True),  # limite inclusivo: "em 24 h" (SPEC-RF04 §8)
        (JANELA_SEM_RESPOSTA + timedelta(minutes=1), True),
    ],
)
async def test_limite_exato_da_janela(
    session: AsyncSession, aluno: Usuario, silencio: timedelta, expira: bool
) -> None:
    session.add(
        _sessao(
            aluno.id,
            id_="s-limite",
            status=StatusSessao.EM_ANDAMENTO,
            agendada_ha=silencio + timedelta(hours=1),
        )
    )
    session.add(_mensagem("s-limite", Remetente.ALUNO, silencio))
    await session.commit()

    assert await expirar_sessoes_ociosas(session, agora=AGORA) == int(expira)
    esperado = StatusSessao.EXPIRADA if expira else StatusSessao.EM_ANDAMENTO
    assert await _status(session, "s-limite") is esperado


# ------------------------------------------------------------- contagem e idempotência
async def test_contagem_do_lote_e_segunda_execucao_sem_efeito(
    session: AsyncSession, aluno: Usuario
) -> None:
    session.add_all(
        [
            _sessao(aluno.id, id_="s-a", status=StatusSessao.EM_ANDAMENTO),
            _sessao(aluno.id, id_="s-b", status=StatusSessao.EM_ANDAMENTO),
            _sessao(
                aluno.id,
                id_="s-viva",
                status=StatusSessao.EM_ANDAMENTO,
                agendada_ha=timedelta(minutes=20),
            ),
        ]
    )
    await session.commit()

    assert await expirar_sessoes_ociosas(session, agora=AGORA) == 2
    # Reexecutar não expira de novo nem mexe na sessão viva (idempotência).
    assert await expirar_sessoes_ociosas(session, agora=AGORA) == 0
    assert await _contar(session, status=StatusSessao.EXPIRADA) == 2
    assert await _status(session, "s-viva") is StatusSessao.EM_ANDAMENTO


async def test_sessao_reservada_por_outra_replica_nao_conta(
    session: AsyncSession, aluno: Usuario, monkeypatch: pytest.MonkeyPatch
) -> None:
    """UPDATE condicional: quem perde a corrida vê ``rowcount == 0`` e segue adiante."""
    session.add(_sessao(aluno.id, id_="s-disputada", status=StatusSessao.EM_ANDAMENTO))
    await session.commit()

    async def _perdeu(*args: Any, **kwargs: Any) -> bool:
        return False

    monkeypatch.setattr(jobs, "_transicionar", _perdeu)
    assert await expirar_sessoes_ociosas(session, agora=AGORA) == 0
    assert await _status(session, "s-disputada") is StatusSessao.EM_ANDAMENTO


async def test_falha_em_uma_sessao_nao_impede_as_outras(
    session: AsyncSession, aluno: Usuario, monkeypatch: pytest.MonkeyPatch
) -> None:
    session.add_all(
        [
            _sessao(aluno.id, id_="s-quebra", status=StatusSessao.EM_ANDAMENTO),
            _sessao(aluno.id, id_="s-ok", status=StatusSessao.EM_ANDAMENTO),
        ]
    )
    await session.commit()

    original = jobs._transicionar

    async def _instavel(sessao: AsyncSession, sessao_id: str, **kw: Any) -> bool:
        if sessao_id == "s-quebra":
            raise RuntimeError("banco fora do ar")
        return await original(sessao, sessao_id, **kw)

    monkeypatch.setattr(jobs, "_transicionar", _instavel)

    assert await expirar_sessoes_ociosas(session, agora=AGORA) == 1
    assert await _status(session, "s-quebra") is StatusSessao.EM_ANDAMENTO
    assert await _status(session, "s-ok") is StatusSessao.EXPIRADA


# ----------------------------------------------------------------- pendentes atrasadas
async def test_pendente_atrasada_demais_expira_em_vez_de_disparar(
    session: AsyncSession, aluno: Usuario
) -> None:
    """A app ficou fora do ar: chamar o aluno um dia depois quebra a hora combinada."""
    session.add(
        _sessao(
            aluno.id,
            id_="s-esquecida",
            status=StatusSessao.PENDENTE,
            agendada_ha=timedelta(days=3),
        )
    )
    await session.commit()

    assert await expirar_sessoes_ociosas(session, agora=AGORA) == 1
    assert await _status(session, "s-esquecida") is StatusSessao.EXPIRADA


async def test_pendente_dentro_da_tolerancia_continua_na_fila(
    session: AsyncSession, aluno: Usuario
) -> None:
    """Atraso curto (ou horário futuro) é problema do disparo, não da expiração."""
    session.add_all(
        [
            _sessao(
                aluno.id,
                id_="s-atrasadinha",
                status=StatusSessao.PENDENTE,
                agendada_ha=timedelta(hours=2),
            ),
            _sessao(
                aluno.id,
                id_="s-futura",
                status=StatusSessao.PENDENTE,
                agendada_ha=timedelta(hours=-2),
            ),
        ]
    )
    await session.commit()

    assert await expirar_sessoes_ociosas(session, agora=AGORA) == 0
    assert await _status(session, "s-atrasadinha") is StatusSessao.PENDENTE
    assert await _status(session, "s-futura") is StatusSessao.PENDENTE


async def test_pendente_atrasada_com_recorrencia_mantem_a_rotina(
    session: AsyncSession, aluno: Usuario
) -> None:
    """Expirar a ocorrência perdida não pode matar a agenda diária do aluno."""
    session.add(
        _sessao(
            aluno.id,
            id_="s-diaria",
            status=StatusSessao.PENDENTE,
            agendada_ha=timedelta(days=3),
            recorrencia="diaria",
        )
    )
    await session.commit()

    assert await expirar_sessoes_ociosas(session, agora=AGORA) == 1
    assert await _status(session, "s-diaria") is StatusSessao.EXPIRADA

    proxima = await session.scalar(
        select(SessaoEstudo).where(SessaoEstudo.status == StatusSessao.PENDENTE)
    )
    assert proxima is not None
    assert proxima.data_agendada.replace(tzinfo=timezone.utc) > AGORA
    assert proxima.recorrencia == "diaria"
    assert proxima.topico_contexto == "viagens"


async def test_pendente_atrasada_sem_recorrencia_nao_reagenda(
    session: AsyncSession, aluno: Usuario
) -> None:
    session.add(
        _sessao(
            aluno.id, id_="s-unica", status=StatusSessao.PENDENTE, agendada_ha=timedelta(days=3)
        )
    )
    await session.commit()

    assert await expirar_sessoes_ociosas(session, agora=AGORA) == 1
    assert await _contar(session, status=StatusSessao.PENDENTE) == 0


# --------------------------------------------------------------------------- consultas
async def test_consultas_devolvem_apenas_os_ids_do_seu_status(
    session: AsyncSession, aluno: Usuario
) -> None:
    session.add_all(
        [
            _sessao(aluno.id, id_="s-ociosa", status=StatusSessao.EM_ANDAMENTO),
            _sessao(
                aluno.id,
                id_="s-atrasada",
                status=StatusSessao.PENDENTE,
                agendada_ha=timedelta(days=2),
            ),
        ]
    )
    await session.commit()

    assert await sessoes_ociosas(session, AGORA) == ["s-ociosa"]
    assert await sessoes_atrasadas(session, AGORA) == ["s-atrasada"]


async def test_relogio_padrao_e_o_de_agora(session: AsyncSession, aluno: Usuario) -> None:
    """Sem ``agora`` explícito, o job usa o relógio do sistema (data antiga expira)."""
    session.add(
        SessaoEstudo(
            agente_id=AGENTE_TESTE,
            id="s-antiga",
            usuario_id=aluno.id,
            data_agendada=datetime.now(timezone.utc) - timedelta(days=2),
            status=StatusSessao.EM_ANDAMENTO,
        )
    )
    await session.commit()

    assert await expirar_sessoes_ociosas(session) == 1
    assert await _status(session, "s-antiga") is StatusSessao.EXPIRADA
