"""Contratos de voz: transcrição (STT) e síntese (TTS).

``language=""`` permite detecção automática; um código explícito informa o idioma
ao provedor quando ele aceita essa opção.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable


class VoiceError(Exception):
    """Falha em um provedor de voz."""

    def __init__(self, provedor: str, mensagem: str) -> None:
        super().__init__(f"[{provedor}] {mensagem}")
        self.provedor = provedor


@runtime_checkable
class STTProvider(Protocol):
    nome: str

    async def transcribe(self, audio: bytes, mime: str, *, language: str, api_key: str) -> str: ...


@runtime_checkable
class TTSProvider(Protocol):
    nome: str

    async def synthesize(
        self, text: str, *, language: str, api_key: str, voice_id: str | None = None
    ) -> tuple[bytes, str]:
        """Retorna (bytes_do_audio, mime_type)."""
        ...
