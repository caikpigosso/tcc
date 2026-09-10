"""Ponto de entrada da aplicação FastAPI."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import router as api_router
from app.config import get_settings
from app.whatsapp import router as whatsapp_router

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Inicia/para recursos de longa duração (scheduler)."""
    settings = get_settings()
    scheduler = None
    try:
        from apscheduler.schedulers.asyncio import AsyncIOScheduler
        from apscheduler.triggers.interval import IntervalTrigger

        from app.db import SessionLocal
        from app.scheduler import disparar_sessoes_pendentes

        async def _tick() -> None:
            async with SessionLocal() as session:
                await disparar_sessoes_pendentes(session)

        scheduler = AsyncIOScheduler()
        scheduler.add_job(
            _tick, IntervalTrigger(seconds=settings.scheduler_intervalo_segundos), id="sessoes"
        )
        scheduler.start()
        log.info("Scheduler iniciado (%ss).", settings.scheduler_intervalo_segundos)
    except Exception as exc:  # noqa: BLE001 — em dev sem banco, seguimos sem scheduler
        log.warning("Scheduler não iniciado: %s", exc)
    yield
    if scheduler:
        scheduler.shutdown(wait=False)


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title=settings.app_name, version="0.1.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(api_router, prefix=settings.api_prefix)
    app.include_router(whatsapp_router)

    @app.get("/health", tags=["infra"])
    async def health() -> dict[str, str]:
        return {"status": "ok", "env": settings.app_env}

    return app


app = create_app()
