"""Rotas /sessoes: agendamentos (RF04). Completa na Fase 2."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas import SessaoIn, SessaoOut
from app.auth.deps import CurrentUser
from app.db import AgenteEstudo, SessaoEstudo, StatusSessao, TipoAgente, get_session

router = APIRouter(prefix="/sessoes", tags=["sessoes"])


@router.get("", response_model=list[SessaoOut])
async def listar(
    usuario: CurrentUser, session: Annotated[AsyncSession, Depends(get_session)]
) -> list[SessaoEstudo]:
    stmt = (
        select(SessaoEstudo)
        .where(SessaoEstudo.usuario_id == usuario.id)
        .order_by(SessaoEstudo.data_agendada.desc())
    )
    return list((await session.scalars(stmt)).all())


@router.post("", response_model=SessaoOut, status_code=status.HTTP_201_CREATED)
async def criar(
    dados: SessaoIn,
    usuario: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> SessaoEstudo:
    agente = await session.get(AgenteEstudo, dados.agente_id)
    if (
        agente is None
        or agente.usuario_id != usuario.id
        or not agente.ativo
        or agente.tipo is not TipoAgente.ESTUDO
    ):
        # 409 também quando o id não existe: não revela agentes de outro aluno.
        raise HTTPException(status.HTTP_409_CONFLICT, "Agente indisponível para agendamento.")
    s = SessaoEstudo(usuario_id=usuario.id, **dados.model_dump())
    session.add(s)
    await session.commit()
    await session.refresh(s)
    return s


@router.delete("/{sessao_id}", status_code=status.HTTP_204_NO_CONTENT)
async def cancelar(
    sessao_id: str,
    usuario: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> None:
    s = await session.get(SessaoEstudo, sessao_id)
    if s is None or s.usuario_id != usuario.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Sessão não encontrada.")
    s.status = StatusSessao.CANCELADA
    await session.commit()
