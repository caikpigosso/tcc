"""Webhook de recebimento da Meta Cloud API (RF01). Lógica completa na Fase 1."""

from __future__ import annotations

import hashlib
import hmac

from fastapi import APIRouter, HTTPException, Query, Request, status

from app.config import get_settings

router = APIRouter(prefix="/webhook/whatsapp", tags=["whatsapp"])


def assinatura_valida(app_secret: str, corpo: bytes, header: str | None) -> bool:
    """Valida ``X-Hub-Signature-256`` (HMAC-SHA256 do corpo com o app secret)."""
    if not header or not header.startswith("sha256="):
        return False
    esperado = hmac.new(app_secret.encode(), corpo, hashlib.sha256).hexdigest()
    return hmac.compare_digest(esperado, header[len("sha256=") :])


@router.get("")
async def verificar(
    hub_mode: str = Query(alias="hub.mode"),
    hub_token: str = Query(alias="hub.verify_token"),
    hub_challenge: str = Query(alias="hub.challenge"),
) -> str:
    """Handshake de verificação exigido pela Meta ao cadastrar o webhook."""
    settings = get_settings()
    if hub_mode == "subscribe" and hub_token == settings.whatsapp_verify_token:
        return hub_challenge
    raise HTTPException(status.HTTP_403_FORBIDDEN, "Token de verificação inválido.")


@router.post("")
async def receber(request: Request) -> dict[str, str]:
    """Recebe eventos. Valida assinatura, persiste e dispara o grafo (Fase 1)."""
    settings = get_settings()
    corpo = await request.body()
    if not assinatura_valida(
        settings.whatsapp_app_secret, corpo, request.headers.get("X-Hub-Signature-256")
    ):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Assinatura inválida.")
    # TODO Fase 1: parsear payload, localizar usuário pelo telefone, persistir Mensagem,
    # transcrever se áudio, montar estado, invocar grafo, enviar respostas.
    return {"status": "recebido"}
