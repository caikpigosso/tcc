"""Cliente de envio para a Meta Cloud API. Implementação completa na Fase 1."""

from __future__ import annotations

import httpx

from app.config import Settings


class WhatsAppError(Exception):
    """Falha ao enviar/baixar mídia."""


class WhatsAppClient:
    def __init__(self, settings: Settings) -> None:
        self._base = f"https://graph.facebook.com/{settings.whatsapp_api_version}"
        self._phone_id = settings.whatsapp_phone_number_id
        self._headers = {"Authorization": f"Bearer {settings.whatsapp_access_token}"}

    async def send_text(self, to: str, text: str) -> str:
        payload = {"messaging_product": "whatsapp", "to": to, "type": "text", "text": {"body": text}}
        return await self._post("messages", payload)

    async def send_audio(self, to: str, audio: bytes, mime: str) -> str:
        raise NotImplementedError("Fase 3: upload de mídia + envio de áudio")

    async def download_media(self, media_id: str) -> tuple[bytes, str]:
        raise NotImplementedError("Fase 3: download de mídia")

    async def _post(self, path: str, payload: dict) -> str:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.post(
                f"{self._base}/{self._phone_id}/{path}", json=payload, headers=self._headers
            )
        if resp.status_code >= 400:
            raise WhatsAppError(f"HTTP {resp.status_code}: {resp.text[:200]}")
        data = resp.json()
        return str(data.get("messages", [{}])[0].get("id", ""))
