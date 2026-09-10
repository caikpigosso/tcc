"""Agrega todos os routers REST sob o prefixo da API."""

from __future__ import annotations

from fastapi import APIRouter

from app.api import auth, history, materials, me, sessions, tokens

router = APIRouter()
router.include_router(auth.router)
router.include_router(me.router)
router.include_router(tokens.router)
router.include_router(sessions.router)
router.include_router(materials.router)
router.include_router(history.router)
