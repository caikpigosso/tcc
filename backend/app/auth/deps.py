"""Dependências FastAPI de autenticação."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.security import AuthError, decode_access_token
from app.config import Settings, get_settings
from app.db import Usuario, get_session

_bearer = HTTPBearer(auto_error=False)


async def get_current_user(
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> Usuario:
    """Resolve o usuário a partir do header ``Authorization: Bearer <jwt>``."""
    if creds is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Não autenticado.")
    try:
        usuario_id = decode_access_token(
            creds.credentials, settings.jwt_secret, algorithm=settings.jwt_algorithm
        )
    except AuthError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc)) from exc
    usuario = await session.scalar(select(Usuario).where(Usuario.id == usuario_id))
    if usuario is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Usuário não encontrado.")
    return usuario


CurrentUser = Annotated[Usuario, Depends(get_current_user)]
