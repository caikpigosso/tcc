"""Rotas /historico e /dashboard/resumo."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas import MensagemOut, ResumoOut, SessaoOut
from app.auth.deps import CurrentUser
from app.db import MaterialContexto, Mensagem, SessaoEstudo, StatusSessao, TipoConteudo, get_session

router = APIRouter(tags=["historico"])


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
        select(func.count()).select_from(SessaoEstudo).where(
            SessaoEstudo.usuario_id == usuario.id, SessaoEstudo.status == StatusSessao.PENDENTE
        )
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
