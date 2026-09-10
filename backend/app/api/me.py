"""Rotas /me: perfil do aluno."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas import PerfilPatch, UsuarioOut
from app.auth.deps import CurrentUser
from app.db import Usuario, get_session

router = APIRouter(prefix="/me", tags=["perfil"])


@router.get("", response_model=UsuarioOut)
async def perfil(usuario: CurrentUser) -> Usuario:
    """Perfil do aluno autenticado, incluindo a preferência de áudio."""
    return usuario


@router.patch("", response_model=UsuarioOut)
async def atualizar(
    dados: PerfilPatch,
    usuario: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> Usuario:
    """Atualiza apenas os campos enviados — o que vier ausente permanece intacto.

    Vale também para ``preferencia_audio``: só é gravada quando o corpo traz
    ``true`` ou ``false`` explicitamente.
    """
    for campo, valor in dados.model_dump(exclude_none=True).items():
        setattr(usuario, campo, valor)
    await session.commit()
    await session.refresh(usuario)
    return usuario
