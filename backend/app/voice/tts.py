"""Adaptadores TTS — implementação na Fase 3."""

from __future__ import annotations

from app.voice.base import VoiceError


class ElevenLabsTTS:
    nome = "elevenlabs"

    async def synthesize(
        self, text: str, *, language: str, api_key: str, voice_id: str | None = None
    ) -> tuple[bytes, str]:
        raise VoiceError(self.nome, "TTS ainda não implementado (Fase 3).")


class FishAudioTTS:
    nome = "fishaudio"

    async def synthesize(
        self, text: str, *, language: str, api_key: str, voice_id: str | None = None
    ) -> tuple[bytes, str]:
        raise VoiceError(self.nome, "TTS ainda não implementado (Fase 3).")
