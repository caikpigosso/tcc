"""Métricas de desempenho do aluno (``GET /dashboard/metricas``).

O que está sob teste é a honestidade dos números: a agregação sai do banco,
nunca mistura alunos, respeita a janela pedida, corta os dias pela meia-noite do
**aluno** (não a de UTC) e se recusa a transformar amostra pequena em taxa.

Banco em SQLite na memória; nada aqui toca a rede.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Sequence
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api import history
from app.auth.deps import get_current_user
from app.db import (
    Base,
    Mensagem,
    Remetente,
    SessaoEstudo,
    StatusSessao,
    TipoConteudo,
    Usuario,
    get_session,
)
from tests.conftest import AGENTE_TESTE

# 2026-09-10 15:00 UTC = 11:00 em Campo_Grande (UTC-4). "Hoje", para o aluno
# padrão destes testes, é 2026-09-10.
AGORA = datetime(2026, 9, 10, 15, 0, tzinfo=timezone.utc)

CAMPO_GRANDE = ZoneInfo("America/Campo_Grande")
TOKYO = ZoneInfo("Asia/Tokyo")
NOVA_YORK = ZoneInfo("America/New_York")

ALUNOS: dict[str, str] = {
    "u-1": "America/Campo_Grande",
    "u-2": "America/Campo_Grande",
    "u-tokyo": "Asia/Tokyo",
    "u-ny": "America/New_York",
}


def instante(dia: str, hora: int = 12, minuto: int = 0, fuso: ZoneInfo = CAMPO_GRANDE) -> datetime:
    """Instante UTC correspondente a uma hora **local** do aluno.

    Escrever os cenários no relógio do aluno é o que deixa visível quando o
    agrupamento erra o dia: é assim que ele conta a própria rotina.
    """
    local = datetime.fromisoformat(f"{dia}T{hora:02d}:{minuto:02d}:00").replace(tzinfo=fuso)
    return local.astimezone(timezone.utc)


# ------------------------------------------------------------------------ fixtures
@pytest_asyncio.fixture
async def fabrica() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Banco novo a cada teste, já com os alunos de referência cadastrados."""
    engine = create_async_engine(
        "sqlite+aiosqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sessoes = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    async with sessoes() as sessao:
        for indice, (identificador, fuso) in enumerate(ALUNOS.items(), start=1):
            sessao.add(
                Usuario(
                    id=identificador,
                    nome=f"Aluno {indice}",
                    telefone_whatsapp=f"+55679000000{indice:02d}",
                    email=f"{identificador}@exemplo.com",
                    senha_hash="x",
                    fuso_horario=fuso,
                )
            )
        await sessao.commit()
    yield sessoes
    await engine.dispose()


@pytest.fixture(autouse=True)
def relogio(monkeypatch: pytest.MonkeyPatch) -> Callable[[datetime], None]:
    """Congela o "agora" do módulo; devolve um ajustador para os casos especiais."""

    def _fixar(momento: datetime) -> None:
        monkeypatch.setattr(history, "agora_utc", lambda: momento)

    _fixar(AGORA)
    return _fixar


# ------------------------------------------------------------------------ auxiliares
async def semear(
    fabrica: async_sessionmaker[AsyncSession],
    usuario_id: str,
    *,
    aluno: Sequence[datetime] = (),
    audios: Sequence[datetime] = (),
    correcoes: Sequence[datetime] = (),
    agente: Sequence[datetime] = (),
) -> None:
    """Grava o histórico do aluno numa única sessão de estudo.

    ``correcoes`` são mensagens do agente com ``tipo_conteudo = correcao``
    (SPEC-RF02 §6) e ``agente`` é a fala normal do tutor — nenhuma das duas pode
    entrar na conta de mensagens do aluno.
    """
    async with fabrica() as sessao:
        estudo = SessaoEstudo(
            agente_id=AGENTE_TESTE,
            usuario_id=usuario_id,
            data_agendada=AGORA,
            status=StatusSessao.CONCLUIDA,
        )
        sessao.add(estudo)
        await sessao.flush()
        grupos = (
            (aluno, Remetente.ALUNO, TipoConteudo.TEXTO),
            (audios, Remetente.ALUNO, TipoConteudo.AUDIO),
            (correcoes, Remetente.AGENTE, TipoConteudo.CORRECAO),
            (agente, Remetente.AGENTE, TipoConteudo.TEXTO),
        )
        for momentos, remetente, tipo in grupos:
            for momento in momentos:
                sessao.add(
                    Mensagem(
                        sessao_id=estudo.id,
                        remetente=remetente,
                        tipo_conteudo=tipo,
                        conteudo_texto="conteúdo",
                        enviada_em=momento,
                    )
                )
        await sessao.commit()


async def pedir(
    fabrica: async_sessionmaker[AsyncSession],
    usuario_id: str | None,
    **params: int,
) -> Response:
    """Chama a rota; ``usuario_id=None`` deixa a autenticação real no caminho."""
    app = FastAPI()
    app.include_router(history.router)

    async def _sessao() -> AsyncIterator[AsyncSession]:
        async with fabrica() as sessao:
            yield sessao

    app.dependency_overrides[get_session] = _sessao
    if usuario_id is not None:
        async with fabrica() as sessao:
            usuario = await sessao.get(Usuario, usuario_id)
        assert usuario is not None
        app.dependency_overrides[get_current_user] = lambda: usuario

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://teste") as http:
        return await http.get("/dashboard/metricas", params=params)


async def metricas(
    fabrica: async_sessionmaker[AsyncSession], usuario_id: str = "u-1", **params: int
) -> dict[str, Any]:
    resposta = await pedir(fabrica, usuario_id, **params)
    assert resposta.status_code == 200, resposta.text
    corpo: dict[str, Any] = resposta.json()
    return corpo


def por_dia(corpo: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {ponto["dia"]: ponto for ponto in corpo["serie"]}


# ------------------------------------------------------------------------ agregação
async def test_agregacao_separa_aluno_audio_e_correcao(
    fabrica: async_sessionmaker[AsyncSession],
) -> None:
    """Números conferidos um a um num histórico montado à mão."""
    await semear(
        fabrica,
        "u-1",
        aluno=[
            instante("2026-09-10", 8),
            instante("2026-09-10", 9),
            instante("2026-09-10", 10),
            instante("2026-09-09", 14),
            instante("2026-09-09", 15),
        ],
        audios=[instante("2026-09-10", 10, 30)],
        correcoes=[instante("2026-09-10", 9, 5), instante("2026-09-09", 14, 2)],
        agente=[instante("2026-09-10", 8, 1), instante("2026-09-09", 14, 1)],
    )

    corpo = await metricas(fabrica)

    assert corpo["dias"] == 30
    assert len(corpo["serie"]) == 30
    assert corpo["inicio"] == "2026-08-12"
    assert corpo["fim"] == "2026-09-10"
    # A fala do tutor não vira prática do aluno; a correção não vira mensagem.
    assert corpo["mensagens_aluno"] == 6
    assert corpo["audios_aluno"] == 1
    assert corpo["correcoes"] == 2
    assert corpo["proporcao_audio"] == pytest.approx(1 / 6, abs=0.001)
    assert corpo["dias_ativos"] == 2

    dias = por_dia(corpo)
    assert dias["2026-09-10"] == {
        "dia": "2026-09-10",
        "mensagens_aluno": 4,
        "audios_aluno": 1,
        "correcoes": 1,
    }
    assert dias["2026-09-09"]["mensagens_aluno"] == 2
    assert dias["2026-09-09"]["correcoes"] == 1
    assert dias["2026-08-30"]["mensagens_aluno"] == 0


async def test_serie_vem_preenchida_de_ponta_a_ponta(
    fabrica: async_sessionmaker[AsyncSession],
) -> None:
    """Dias sem prática existem na resposta, zerados: o gráfico não inventa buraco."""
    await semear(fabrica, "u-1", aluno=[instante("2026-09-01", 20)])

    corpo = await metricas(fabrica, dias=7)

    assert [ponto["dia"] for ponto in corpo["serie"]] == [
        "2026-09-04",
        "2026-09-05",
        "2026-09-06",
        "2026-09-07",
        "2026-09-08",
        "2026-09-09",
        "2026-09-10",
    ]
    assert all(ponto["mensagens_aluno"] == 0 for ponto in corpo["serie"])


# ------------------------------------------------------------------------ isolamento
async def test_nao_conta_historico_de_outro_aluno(
    fabrica: async_sessionmaker[AsyncSession],
) -> None:
    await semear(
        fabrica,
        "u-2",
        aluno=[instante("2026-09-10", h) for h in range(8, 18)],
        audios=[instante("2026-09-09", 9)],
        correcoes=[instante("2026-09-10", 9)],
    )
    await semear(fabrica, "u-1", aluno=[instante("2026-09-10", 8)])

    corpo = await metricas(fabrica, "u-1")

    assert corpo["mensagens_aluno"] == 1
    assert corpo["audios_aluno"] == 0
    assert corpo["correcoes"] == 0
    assert corpo["dias_ativos"] == 1
    assert por_dia(corpo)["2026-09-10"]["mensagens_aluno"] == 1
    # E o vizinho continua vendo o que é dele.
    assert (await metricas(fabrica, "u-2"))["mensagens_aluno"] == 11


async def test_aluno_sem_historico_recebe_estrutura_vazia_coerente(
    fabrica: async_sessionmaker[AsyncSession],
) -> None:
    corpo = await metricas(fabrica)

    assert len(corpo["serie"]) == 30
    assert corpo["mensagens_aluno"] == 0
    assert corpo["correcoes"] == 0
    assert corpo["proporcao_audio"] is None
    assert corpo["dias_ativos"] == 0
    assert corpo["sequencia_atual"] == 0
    assert corpo["melhor_sequencia"] == 0
    assert corpo["taxa_correcao"]["taxa_por_100"] is None
    assert corpo["taxa_correcao"]["amostra_suficiente"] is False
    assert corpo["tendencia"]["variacao_por_100"] is None
    assert corpo["tendencia"]["amostra_suficiente"] is False


# ---------------------------------------------------------------------------- janela
async def test_janela_recorta_o_periodo_pedido(fabrica: async_sessionmaker[AsyncSession]) -> None:
    await semear(
        fabrica,
        "u-1",
        aluno=[
            instante("2026-08-01", 12),  # 40 dias atrás
            instante("2026-09-01", 12),  # dentro dos 30
        ],
    )

    de_30 = await metricas(fabrica, dias=30)
    de_90 = await metricas(fabrica, dias=90)

    assert de_30["mensagens_aluno"] == 1
    assert de_30["inicio"] == "2026-08-12"
    assert de_90["mensagens_aluno"] == 2
    assert de_90["inicio"] == "2026-06-13"
    assert por_dia(de_90)["2026-08-01"]["mensagens_aluno"] == 1


async def test_fronteira_da_janela_e_a_meia_noite_do_aluno(
    fabrica: async_sessionmaker[AsyncSession],
) -> None:
    """00:00 do primeiro dia entra; um minuto antes, não."""
    await semear(
        fabrica,
        "u-1",
        aluno=[instante("2026-08-12", 0, 0)],
        audios=[instante("2026-08-11", 23, 59)],
    )

    corpo = await metricas(fabrica, dias=30)

    assert corpo["mensagens_aluno"] == 1
    assert corpo["audios_aluno"] == 0
    assert por_dia(corpo)["2026-08-12"]["mensagens_aluno"] == 1


@pytest.mark.parametrize("dias", [3, 0, 91, 365])
async def test_janela_fora_do_intervalo_permitido_e_recusada(
    fabrica: async_sessionmaker[AsyncSession], dias: int
) -> None:
    assert (await pedir(fabrica, "u-1", dias=dias)).status_code == 422


# ------------------------------------------------------------------------------ fuso
async def test_mensagem_da_noite_cai_no_dia_do_aluno_e_nao_no_de_utc(
    fabrica: async_sessionmaker[AsyncSession],
) -> None:
    """22:30 em Campo_Grande já é o dia seguinte em UTC — e o dia certo é o do aluno."""
    noite = instante("2026-09-09", 22, 30)
    madrugada = instante("2026-09-10", 1, 0)
    assert noite.astimezone(timezone.utc).date().isoformat() == "2026-09-10"  # armadilha

    await semear(fabrica, "u-1", aluno=[noite, madrugada])

    dias = por_dia(await metricas(fabrica))

    assert dias["2026-09-09"]["mensagens_aluno"] == 1
    assert dias["2026-09-10"]["mensagens_aluno"] == 1


async def test_mesmo_instante_cai_em_dias_diferentes_conforme_o_fuso(
    fabrica: async_sessionmaker[AsyncSession],
) -> None:
    """Um único instante, dois alunos, dois calendários."""
    momento = datetime(
        2026, 9, 9, 20, 0, tzinfo=timezone.utc
    )  # 09/09 16h em CG, 10/09 5h em Tóquio
    await semear(fabrica, "u-1", aluno=[momento])
    await semear(fabrica, "u-tokyo", aluno=[momento])

    campo_grande = por_dia(await metricas(fabrica, "u-1"))
    tokyo = por_dia(await metricas(fabrica, "u-tokyo"))

    assert campo_grande["2026-09-09"]["mensagens_aluno"] == 1
    assert campo_grande["2026-09-10"]["mensagens_aluno"] == 0
    assert tokyo["2026-09-10"]["mensagens_aluno"] == 1
    assert tokyo["2026-09-09"]["mensagens_aluno"] == 0


async def test_virada_do_horario_de_verao_nao_desloca_os_dias(
    fabrica: async_sessionmaker[AsyncSession], relogio: Callable[[datetime], None]
) -> None:
    """Nova York sai do horário de verão em 02/11/2025: o dia 02 tem 25 horas.

    Um deslocamento fixo para a janela inteira (o atalho comum) jogaria a
    mensagem das 23h30 do dia 02 para o dia 03.
    """
    relogio(datetime(2025, 11, 5, 15, 0, tzinfo=timezone.utc))
    await semear(
        fabrica,
        "u-ny",
        aluno=[
            instante("2025-11-02", 1, 30, fuso=NOVA_YORK),  # ainda no horário de verão
            instante("2025-11-02", 23, 30, fuso=NOVA_YORK),  # já fora dele
            instante("2025-11-03", 0, 30, fuso=NOVA_YORK),
        ],
    )

    dias = por_dia(await metricas(fabrica, "u-ny"))

    assert dias["2025-11-02"]["mensagens_aluno"] == 2
    assert dias["2025-11-03"]["mensagens_aluno"] == 1


# ------------------------------------------------------------------- amostra pequena
async def test_amostra_pequena_nao_vira_taxa(fabrica: async_sessionmaker[AsyncSession]) -> None:
    """3 mensagens e 1 correção não são "33 por 100": são ruído."""
    await semear(
        fabrica,
        "u-1",
        aluno=[instante("2026-09-10", h) for h in (8, 9, 10)],
        correcoes=[instante("2026-09-10", 9, 1)],
    )

    taxa = (await metricas(fabrica))["taxa_correcao"]

    assert taxa["mensagens_aluno"] == 3
    assert taxa["correcoes"] == 1  # os brutos continuam visíveis
    assert taxa["taxa_por_100"] is None
    assert taxa["amostra_suficiente"] is False


async def test_taxa_aparece_ao_atingir_a_amostra_minima(
    fabrica: async_sessionmaker[AsyncSession],
) -> None:
    await semear(
        fabrica,
        "u-1",
        aluno=[instante("2026-09-08", 8, minuto) for minuto in range(20)],
        correcoes=[instante("2026-09-08", 9, minuto) for minuto in range(5)],
    )

    corpo = await metricas(fabrica)

    assert corpo["amostra_minima"] == 20
    assert corpo["taxa_correcao"]["amostra_suficiente"] is True
    assert corpo["taxa_correcao"]["taxa_por_100"] == 25.0


async def test_tendencia_mede_melhora_entre_as_metades_da_janela(
    fabrica: async_sessionmaker[AsyncSession],
) -> None:
    """Mesmo volume nas duas metades, menos correção na recente: variação negativa."""
    await semear(
        fabrica,
        "u-1",
        aluno=(
            [instante("2026-08-20", 8, minuto) for minuto in range(40)]
            + [instante("2026-09-05", 8, minuto) for minuto in range(40)]
        ),
        correcoes=(
            [instante("2026-08-20", 10, minuto) for minuto in range(8)]
            + [instante("2026-09-05", 10, minuto) for minuto in range(2)]
        ),
    )

    tendencia = (await metricas(fabrica))["tendencia"]

    assert tendencia["anterior"]["inicio"] == "2026-08-12"
    assert tendencia["anterior"]["fim"] == "2026-08-26"
    assert tendencia["recente"]["inicio"] == "2026-08-27"
    assert tendencia["recente"]["fim"] == "2026-09-10"
    assert tendencia["anterior"]["taxa_por_100"] == 20.0
    assert tendencia["recente"]["taxa_por_100"] == 5.0
    assert tendencia["variacao_por_100"] == -15.0
    assert tendencia["amostra_suficiente"] is True


async def test_tendencia_cala_quando_uma_das_metades_e_curta(
    fabrica: async_sessionmaker[AsyncSession],
) -> None:
    """Comparar 40 mensagens com 3 não diz nada sobre o aluno."""
    await semear(
        fabrica,
        "u-1",
        aluno=(
            [instante("2026-08-20", 8, minuto) for minuto in range(40)]
            + [instante("2026-09-05", 8, minuto) for minuto in range(3)]
        ),
        correcoes=[instante("2026-08-20", 10, minuto) for minuto in range(8)],
    )

    tendencia = (await metricas(fabrica))["tendencia"]

    assert tendencia["anterior"]["amostra_suficiente"] is True
    assert tendencia["recente"]["amostra_suficiente"] is False
    assert tendencia["recente"]["taxa_por_100"] is None
    assert tendencia["variacao_por_100"] is None
    assert tendencia["amostra_suficiente"] is False


# ------------------------------------------------------------------------ constância
async def test_sequencia_conta_dias_seguidos_de_pratica(
    fabrica: async_sessionmaker[AsyncSession],
) -> None:
    await semear(
        fabrica,
        "u-1",
        aluno=[
            instante(dia, 19)
            for dia in ("2026-09-10", "2026-09-09", "2026-09-08", "2026-09-05", "2026-09-04")
        ],
    )

    corpo = await metricas(fabrica)

    assert corpo["dias_ativos"] == 5
    assert corpo["sequencia_atual"] == 3
    assert corpo["melhor_sequencia"] == 3


async def test_dia_de_hoje_ainda_vazio_nao_quebra_a_sequencia(
    fabrica: async_sessionmaker[AsyncSession],
) -> None:
    """São 11h para o aluno: ele ainda tem o dia inteiro para estudar."""
    await semear(fabrica, "u-1", aluno=[instante("2026-09-09", 19), instante("2026-09-08", 19)])

    corpo = await metricas(fabrica)

    assert por_dia(corpo)["2026-09-10"]["mensagens_aluno"] == 0
    assert corpo["sequencia_atual"] == 2


# --------------------------------------------------------------------------- proteção
async def test_rota_exige_autenticacao(fabrica: async_sessionmaker[AsyncSession]) -> None:
    resposta = await pedir(fabrica, None)

    assert resposta.status_code == 401
