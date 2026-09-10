"""Adaptadores STT — implementação na Fase 3."""

from __future__ import annotations

from app.voice.base import VoiceError


class ElevenLabsSTT:
    nome = "elevenlabs"

    async def transcribe(self, audio: bytes, mime: str, *, language: str, api_key: str) -> str:
        raise VoiceError(self.nome, "STT ainda não implementado (Fase 3).")


class FishAudioSTT:
    nome = "fishaudio"

    async def transcribe(self, audio: bytes, mime: str, *, language: str, api_key: str) -> str:
        raise VoiceError(self.nome, "STT ainda não implementado (Fase 3).")
