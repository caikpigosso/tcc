"""Voz: STT e TTS agnósticos de provedor."""

from app.voice.base import STTProvider, TTSProvider, VoiceError

__all__ = ["STTProvider", "TTSProvider", "VoiceError"]
