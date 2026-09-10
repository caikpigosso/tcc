"""Rotas /auth: registro e login."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas import LoginIn, RegistroIn, TokenOut, UsuarioOut
from app.auth import create_access_token, hash_password, verify_password
from app.config import Settings, get_settings
from app.db import ConfiguracaoAPI, Usuario, get_session

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/register", response_model=UsuarioOut, status_code=status.HTTP_201_CREATED)
async def registrar(
    dados: RegistroIn, session: Annotated[AsyncSession, Depends(get_session)]
) -> Usuario:
    existe = await session.scalar(
        select(Usuario).where(
            (Usuario.email == dados.email) | (Usuario.telefone_whatsapp == dados.telefone_whatsapp)
        )
    )
    if existe:
        raise HTTPException(status.HTTP_409_CONFLICT, "E-mail ou telefone já cadastrado.")
    usuario = Usuario(
        nome=dados.nome,
        email=dados.email,
        telefone_whatsapp=dados.telefone_whatsapp,
        senha_hash=hash_password(dados.senha),
        idioma_alvo=dados.idioma_alvo,
        idioma_materno=dados.idioma_materno,
    )
    usuario.configuracao = ConfiguracaoAPI()
    session.add(usuario)
    await session.commit()
    await session.refresh(usuario)
    return usuario


@router.post("/login", response_model=TokenOut)
async def login(
    dados: LoginIn,
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> TokenOut:
    usuario = await session.scalar(select(Usuario).where(Usuario.email == dados.email))
    if usuario is None or not verify_password(dados.senha, usuario.senha_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Credenciais inválidas.")
    token = create_access_token(
        usuario.id,
        settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
        expires_minutes=settings.jwt_expire_minutes,
    )
    return TokenOut(access_token=token)
