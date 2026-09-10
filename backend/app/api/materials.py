"""Rotas /materiais: URLs de contexto (RF05). Processamento na Fase 5."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas import MaterialIn, MaterialOut
from app.auth.deps import CurrentUser
from app.db import MaterialContexto, StatusMaterial, get_session

router = APIRouter(prefix="/materiais", tags=["materiais"])


@router.get("", response_model=list[MaterialOut])
async def listar(
    usuario: CurrentUser, session: Annotated[AsyncSession, Depends(get_session)]
) -> list[MaterialOut]:
    stmt = (
        select(
            MaterialContexto.url_origem,
            func.max(MaterialContexto.titulo),
            func.max(MaterialContexto.status),
            func.min(MaterialContexto.criado_em),
        )
        .where(MaterialContexto.usuario_id == usuario.id)
        .group_by(MaterialContexto.url_origem)
        .order_by(func.min(MaterialContexto.criado_em).desc())
    )
    linhas = (await session.execute(stmt)).all()
    return [
        MaterialOut(url_origem=u, titulo=t, status=str(getattr(s, "value", s)), criado_em=c)
        for u, t, s, c in linhas
    ]


@router.post("", response_model=MaterialOut, status_code=status.HTTP_202_ACCEPTED)
async def adicionar(
    dados: MaterialIn,
    usuario: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> MaterialOut:
    # Registra um placeholder "processando"; o pipeline real (Fase 5) preenche chunks.
    m = MaterialContexto(
        usuario_id=usuario.id,
        url_origem=dados.url,
        chunk_indice=0,
        conteudo_extraido="",
        status=StatusMaterial.PROCESSANDO,
    )
    session.add(m)
    await session.commit()
    await session.refresh(m)
    return MaterialOut(url_origem=m.url_origem, titulo=m.titulo, status=m.status.value, criado_em=m.criado_em)
