"""Rotas /tokens: gestão dos tokens de API do aluno (RF06)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas import Provedor, TokenProvedorIn, TokenProvedorOut
from app.auth.deps import CurrentUser
from app.config import Settings, get_settings
from app.crypto import TokenCipher
from app.db import ConfiguracaoAPI, get_session

router = APIRouter(prefix="/tokens", tags=["tokens"])

_PROVEDORES: tuple[Provedor, ...] = ("openai", "anthropic", "deepseek", "elevenlabs", "fishaudio")


def _col_token(p: str) -> str:
    return f"token_{p}_criptografado"


def _col_ultimos4(p: str) -> str:
    return f"ultimos4_{p}"


async def _config_do_usuario(usuario: CurrentUser, session: AsyncSession) -> ConfiguracaoAPI:
    await session.refresh(usuario, attribute_names=["configuracao"])
    if usuario.configuracao is None:
        usuario.configuracao = ConfiguracaoAPI()
        session.add(usuario.configuracao)
        await session.flush()
    return usuario.configuracao


@router.get("", response_model=list[TokenProvedorOut])
async def listar(
    usuario: CurrentUser, session: Annotated[AsyncSession, Depends(get_session)]
) -> list[TokenProvedorOut]:
    cfg = await _config_do_usuario(usuario, session)
    return [
        TokenProvedorOut(
            provedor=p,
            ativo=bool(getattr(cfg, _col_token(p))),
            ultimos4=getattr(cfg, _col_ultimos4(p)),
            atualizado_em=cfg.atualizado_em,
        )
        for p in _PROVEDORES
    ]


@router.put("/{provedor}", response_model=TokenProvedorOut)
async def salvar(
    provedor: Provedor,
    dados: TokenProvedorIn,
    usuario: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> TokenProvedorOut:
    # TODO Fase 2: validar o token com uma chamada barata ao provedor antes de salvar (422 em falha).
    cipher = TokenCipher(settings.master_key)
    cfg = await _config_do_usuario(usuario, session)
    setattr(cfg, _col_token(provedor), cipher.encrypt(dados.token, usuario.id))
    setattr(cfg, _col_ultimos4(provedor), TokenCipher.ultimos4(dados.token))
    await session.commit()
    await session.refresh(cfg)
    return TokenProvedorOut(
        provedor=provedor,
        ativo=True,
        ultimos4=getattr(cfg, _col_ultimos4(provedor)),
        atualizado_em=cfg.atualizado_em,
    )


@router.delete("/{provedor}", status_code=status.HTTP_204_NO_CONTENT)
async def remover(
    provedor: Provedor,
    usuario: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> None:
    cfg = await _config_do_usuario(usuario, session)
    if not getattr(cfg, _col_token(provedor)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Token não cadastrado.")
    setattr(cfg, _col_token(provedor), None)
    setattr(cfg, _col_ultimos4(provedor), None)
    await session.commit()
