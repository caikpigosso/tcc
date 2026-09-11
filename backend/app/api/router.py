"""Agrega todos os routers REST sob o prefixo da API."""

from __future__ import annotations

from fastapi import APIRouter

from app.api import agents, auth, history, materials, me, sessions, tokens, voice

router = APIRouter()
router.include_router(auth.router)
router.include_router(me.router)
router.include_router(tokens.router)
router.include_router(agents.router)
router.include_router(sessions.router)
router.include_router(materials.router)
router.include_router(history.router)
router.include_router(voice.router)
