"""Rotas /historico, /dashboard/resumo e /dashboard/metricas."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Annotated
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, Query
from sqlalchemy import ColumnElement, case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas import (
    MensagemOut,
    MetricasOut,
    PontoDiarioOut,
    ResumoOut,
    SessaoOut,
    TaxaCorrecaoOut,
    TendenciaOut,
)
from app.auth.deps import CurrentUser
from app.db import (
    MaterialContexto,
    Mensagem,
    Remetente,
    SessaoEstudo,
    StatusSessao,
    TipoConteudo,
    get_session,
)

router = APIRouter(tags=["historico"])

# Janela de análise (em dias do calendário do aluno, o de hoje incluído).
JANELA_PADRAO = 30
JANELA_MINIMA = 7
JANELA_MAXIMA = 90

# Mensagens do aluno exigidas para um período render uma taxa de correção.
# Abaixo disso a taxa é devolvida como nula: com 5 mensagens, uma única
# correção mexe 20 pontos na conta e o número diria mais sobre o acaso do que
# sobre o aluno.
AMOSTRA_MINIMA = 20


@router.get("/historico", response_model=list[MensagemOut])
async def historico(
    usuario: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_session)],
    sessao_id: str = Query(),
) -> list[Mensagem]:
    stmt = (
        select(Mensagem)
        .join(SessaoEstudo)
        .where(SessaoEstudo.usuario_id == usuario.id, Mensagem.sessao_id == sessao_id)
        .order_by(Mensagem.enviada_em)
    )
    return list((await session.scalars(stmt)).all())


@router.get("/dashboard/resumo", response_model=ResumoOut)
async def resumo(
    usuario: CurrentUser, session: Annotated[AsyncSession, Depends(get_session)]
) -> ResumoOut:
    agora = datetime.now(timezone.utc)
    ha_7_dias = agora - timedelta(days=7)

    sessoes_agendadas = await session.scalar(
        select(func.count())
        .select_from(SessaoEstudo)
        .where(SessaoEstudo.usuario_id == usuario.id, SessaoEstudo.status == StatusSessao.PENDENTE)
    )
    correcoes = await session.scalar(
        select(func.count())
        .select_from(Mensagem)
        .join(SessaoEstudo)
        .where(
            SessaoEstudo.usuario_id == usuario.id,
            Mensagem.tipo_conteudo == TipoConteudo.CORRECAO,
            Mensagem.enviada_em >= ha_7_dias,
        )
    )
    materiais = await session.scalar(
        select(func.count(func.distinct(MaterialContexto.url_origem))).where(
            MaterialContexto.usuario_id == usuario.id
        )
    )
    proxima = await session.scalar(
        select(SessaoEstudo)
        .where(SessaoEstudo.usuario_id == usuario.id, SessaoEstudo.status == StatusSessao.PENDENTE)
        .order_by(SessaoEstudo.data_agendada)
        .limit(1)
    )
    return ResumoOut(
        sessoes_agendadas=int(sessoes_agendadas or 0),
        correcoes_semana=int(correcoes or 0),
        materiais_cadastrados=int(materiais or 0),
        proxima_sessao=SessaoOut.model_validate(proxima) if proxima else None,
    )


# --------------------------------------------------------------------- métricas
def agora_utc() -> datetime:
    """Relógio das métricas, substituível nos testes (como em ``agents/runner.py``)."""
    return datetime.now(timezone.utc)


def _fuso_do_aluno(nome: str) -> ZoneInfo:
    """Fuso salvo no perfil; cai em UTC se o nome estiver corrompido."""
    try:
        return ZoneInfo(nome)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def _fronteiras(fuso: ZoneInfo, agora: datetime, dias: int) -> list[datetime]:
    """Instantes UTC que separam os dias locais da janela (``dias + 1`` fronteiras).

    O dia começa à meia-noite **do aluno**, não à do servidor. Quem estuda às
    21h em ``America/Campo_Grande`` (UTC-4) já é dia seguinte em UTC: agrupar
    pelo relógio do servidor jogaria a sessão da noite para o dia errado e
    partiria a sequência de estudo em duas. Cada fronteira é convertida
    individualmente pelo ``zoneinfo``, de modo que uma virada de horário de
    verão dentro da janela desloque só os dias posteriores a ela.
    """
    hoje = agora.astimezone(fuso).date()
    primeiro = hoje - timedelta(days=dias - 1)
    return [
        datetime.combine(primeiro + timedelta(days=i), time.min, tzinfo=fuso).astimezone(
            timezone.utc
        )
        for i in range(dias + 1)
    ]


def _indice_do_dia(fronteiras: list[datetime]) -> ColumnElement[int]:
    """``CASE`` que devolve o índice do dia local de cada mensagem.

    Agrupar por dia local exigiria uma função de data com fuso — ``AT TIME
    ZONE`` no PostgreSQL, ``date(coluna, '-4 hours')`` no SQLite — e cada banco
    pensa diferente sobre horário de verão. Aqui as fronteiras já chegam
    calculadas em UTC e viram uma expressão que o próprio banco avalia: a
    semântica é idêntica nos dois bancos, o resultado é o do ``zoneinfo`` e a
    contagem continua sendo feita pelo ``GROUP BY``, sem trazer mensagem alguma
    para o Python.
    """
    ramos = [
        (
            (Mensagem.enviada_em >= fronteiras[i]) & (Mensagem.enviada_em < fronteiras[i + 1]),
            i,
        )
        for i in range(len(fronteiras) - 1)
    ]
    return case(*ramos, else_=None)


async def _contagens_por_dia(
    session: AsyncSession, usuario_id: str, fronteiras: list[datetime]
) -> dict[int, tuple[int, int, int]]:
    """``{índice do dia: (mensagens do aluno, áudios do aluno, correções)}``.

    Uma linha por dia com movimento, agregada no banco. As correções são
    mensagens do agente com ``tipo_conteudo = correcao`` (SPEC-RF02 §6), então
    não entram na contagem do aluno.
    """
    dia = _indice_do_dia(fronteiras)
    do_aluno = Mensagem.remetente == Remetente.ALUNO
    stmt = (
        select(
            dia.label("dia"),
            func.sum(case((do_aluno, 1), else_=0)).label("mensagens"),
            func.sum(
                case((do_aluno & (Mensagem.tipo_conteudo == TipoConteudo.AUDIO), 1), else_=0)
            ).label("audios"),
            func.sum(case((Mensagem.tipo_conteudo == TipoConteudo.CORRECAO, 1), else_=0)).label(
                "correcoes"
            ),
        )
        .select_from(Mensagem)
        .join(SessaoEstudo, SessaoEstudo.id == Mensagem.sessao_id)
        .where(
            SessaoEstudo.usuario_id == usuario_id,
            Mensagem.enviada_em >= fronteiras[0],
            Mensagem.enviada_em < fronteiras[-1],
        )
        .group_by(dia)
    )
    linhas = (await session.execute(stmt)).all()
    return {
        int(linha.dia): (
            int(linha.mensagens or 0),
            int(linha.audios or 0),
            int(linha.correcoes or 0),
        )
        for linha in linhas
        if linha.dia is not None
    }


def _taxa(pontos: list[PontoDiarioOut]) -> TaxaCorrecaoOut:
    """Correções por 100 mensagens do aluno no trecho, se a amostra permitir."""
    mensagens = sum(p.mensagens_aluno for p in pontos)
    correcoes = sum(p.correcoes for p in pontos)
    suficiente = mensagens >= AMOSTRA_MINIMA
    return TaxaCorrecaoOut(
        inicio=pontos[0].dia,
        fim=pontos[-1].dia,
        mensagens_aluno=mensagens,
        correcoes=correcoes,
        taxa_por_100=round(correcoes * 100 / mensagens, 1) if suficiente else None,
        amostra_suficiente=suficiente,
    )


def _tendencia(serie: list[PontoDiarioOut]) -> TendenciaOut:
    """Compara a primeira metade da janela com a segunda.

    Quando a janela é ímpar, a metade recente fica com o dia extra — é ela que
    o aluno olha primeiro.
    """
    corte = len(serie) // 2
    anterior = _taxa(serie[:corte])
    recente = _taxa(serie[corte:])
    suficiente = anterior.amostra_suficiente and recente.amostra_suficiente
    variacao: float | None = None
    if suficiente and anterior.taxa_por_100 is not None and recente.taxa_por_100 is not None:
        variacao = round(recente.taxa_por_100 - anterior.taxa_por_100, 1)
    return TendenciaOut(
        anterior=anterior, recente=recente, variacao_por_100=variacao, amostra_suficiente=suficiente
    )


def _sequencias(serie: list[PontoDiarioOut]) -> tuple[int, int]:
    """Sequência em curso e a maior da janela, em dias com ao menos uma mensagem.

    O último dia ainda está acontecendo: se hoje o aluno não escreveu, a
    sequência que vinha de ontem continua valendo. Ela só quebra quando um dia
    inteiro passa em branco.
    """
    ativos = [p.mensagens_aluno > 0 for p in serie]
    melhor = corrida = 0
    for ativo in ativos:
        corrida = corrida + 1 if ativo else 0
        melhor = max(melhor, corrida)
    atual = corrida
    if ativos and not ativos[-1]:
        atual = 0
        for ativo in reversed(ativos[:-1]):
            if not ativo:
                break
            atual += 1
    return atual, melhor


@router.get("/dashboard/metricas", response_model=MetricasOut)
async def metricas(
    usuario: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_session)],
    dias: Annotated[
        int,
        Query(
            ge=JANELA_MINIMA,
            le=JANELA_MAXIMA,
            description="Tamanho da janela, em dias do calendário do aluno.",
        ),
    ] = JANELA_PADRAO,
) -> MetricasOut:
    """Evolução da prática do aluno na janela pedida.

    Aluno sem histórico recebe a mesma estrutura, com a série zerada de ponta a
    ponta e as taxas nulas — o painel desenha um gráfico vazio, não um erro.
    """
    fuso = _fuso_do_aluno(usuario.fuso_horario)
    fronteiras = _fronteiras(fuso, agora_utc(), dias)
    contagens = await _contagens_por_dia(session, usuario.id, fronteiras)
    primeiro_dia: date = fronteiras[0].astimezone(fuso).date()

    serie = [
        PontoDiarioOut(
            dia=primeiro_dia + timedelta(days=i),
            mensagens_aluno=contagens.get(i, (0, 0, 0))[0],
            audios_aluno=contagens.get(i, (0, 0, 0))[1],
            correcoes=contagens.get(i, (0, 0, 0))[2],
        )
        for i in range(dias)
    ]

    mensagens = sum(p.mensagens_aluno for p in serie)
    audios = sum(p.audios_aluno for p in serie)
    atual, melhor = _sequencias(serie)
    return MetricasOut(
        inicio=serie[0].dia,
        fim=serie[-1].dia,
        dias=dias,
        fuso_horario=str(fuso),
        amostra_minima=AMOSTRA_MINIMA,
        mensagens_aluno=mensagens,
        audios_aluno=audios,
        correcoes=sum(p.correcoes for p in serie),
        proporcao_audio=round(audios / mensagens, 3) if mensagens else None,
        dias_ativos=sum(1 for p in serie if p.mensagens_aluno),
        sequencia_atual=atual,
        melhor_sequencia=melhor,
        taxa_correcao=_taxa(serie),
        tendencia=_tendencia(serie),
        serie=serie,
    )
