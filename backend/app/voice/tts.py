"""Adaptadores de síntese de fala (TTS): ElevenLabs e Fish Audio.

Os dois endpoints devolvem o **binário do áudio** (não JSON). O adaptador entrega
``(bytes, mime)`` onde o mime corresponde exatamente ao formato pedido ao provedor
— quem envia ao WhatsApp precisa desse dado para escolher entre mensagem de voz e
mídia de áudio comum. Não há conversão de formato aqui (sem `ffmpeg`).

Os utilitários de HTTP/erro moram em ``app.voice.stt`` para não duplicar a lógica de
sanitização da chave nos dois arquivos.
"""

from __future__ import annotations

import httpx

from app.voice.base import VoiceError
from app.voice.stt import (
    TIMEOUT_PADRAO,
    cabecalhos_elevenlabs,
    cabecalhos_fishaudio,
    erro_de_rede,
    erro_http,
    idioma_base,
    tipo_base,
    validar_chave_elevenlabs,
    validar_chave_fishaudio,
)

# --------------------------------------------------------------------- ajustes
ELEVENLABS_TTS_URL_BASE = "https://api.elevenlabs.io/v1/text-to-speech"
ELEVENLABS_TTS_MODELO = "eleven_multilingual_v2"
# Voz pré-definida da ElevenLabs usada quando o aluno não escolheu nenhuma.
ELEVENLABS_VOZ_PADRAO = "21m00Tcm4TlvDq8ikWAM"
# Formatos aceitos pela ElevenLabs: mp3_*, opus_*, wav_*, pcm_*, ulaw_8000, alaw_8000.
# OGG/Opus: o WhatsApp só renderiza mensagem de voz (bolha com forma de onda)
# neste formato; MP3 chega como anexo de áudio comum.
ELEVENLABS_FORMATO_SAIDA = "opus_48000_64"

FISHAUDIO_TTS_URL = "https://api.fish.audio/v1/tts"
FISHAUDIO_TTS_MODELO = "s2-pro"
# Formatos aceitos pela Fish Audio: "mp3", "opus", "wav", "pcm".
FISHAUDIO_FORMATO_SAIDA = "opus"
# Sem `reference_id` a Fish Audio usa a voz padrão da conta.
FISHAUDIO_VOZ_PADRAO: str | None = None

MIME_MP3 = "audio/mpeg"
MIME_OPUS = "audio/ogg; codecs=opus"

_MIME_POR_FAMILIA = {
    "mp3": MIME_MP3,
    "opus": MIME_OPUS,
    "wav": "audio/wav",
    "pcm": "audio/L16",
    "ulaw": "audio/basic",
    "alaw": "audio/basic",
}


def mime_do_formato(formato: str) -> str:
    """Mime correspondente ao formato pedido (``mp3_44100_128`` -> ``audio/mpeg``)."""
    familia = formato.split("_", 1)[0].strip().lower()
    return _MIME_POR_FAMILIA.get(familia, "application/octet-stream")


def _audio_da_resposta(nome: str, resp: httpx.Response, mime: str) -> tuple[bytes, str]:
    """Valida o corpo binário da síntese e devolve ``(bytes, mime)``."""
    if tipo_base(resp.headers.get("content-type", "")).endswith("json"):
        raise VoiceError(nome, "Provedor devolveu JSON no lugar do áudio sintetizado.")
    audio = resp.content
    if not audio:
        raise VoiceError(nome, "Provedor devolveu áudio vazio.")
    return audio, mime


class _TTSBase:
    """Infraestrutura comum aos adaptadores de síntese."""

    nome = "tts"

    def __init__(
        self,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: httpx.Timeout | float = TIMEOUT_PADRAO,
    ) -> None:
        """``transport`` existe para os testes injetarem ``httpx.MockTransport``.

        Em produção fica ``None`` e o `httpx` usa o transporte real.
        """
        self._transport = transport
        self._timeout = timeout

    def _cliente(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=self._timeout, transport=self._transport)

    def _validar_texto(self, text: str) -> str:
        texto = text.strip()
        if not texto:
            raise VoiceError(self.nome, "Texto vazio: nada a sintetizar.")
        return texto


class ElevenLabsTTS(_TTSBase):
    """Síntese via ElevenLabs (`POST /v1/text-to-speech/{voice_id}`)."""

    nome = "elevenlabs"

    def __init__(
        self,
        *,
        modelo: str = ELEVENLABS_TTS_MODELO,
        voz_padrao: str = ELEVENLABS_VOZ_PADRAO,
        formato: str = ELEVENLABS_FORMATO_SAIDA,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: httpx.Timeout | float = TIMEOUT_PADRAO,
    ) -> None:
        super().__init__(transport=transport, timeout=timeout)
        self._modelo = modelo
        self._voz_padrao = voz_padrao
        self._formato = formato

    async def validar_chave(self, api_key: str) -> None:
        """Confere a chave sem gastar cota (ver :func:`validar_chave_elevenlabs`)."""
        await validar_chave_elevenlabs(api_key, transport=self._transport)

    async def synthesize(
        self, text: str, *, language: str, api_key: str, voice_id: str | None = None
    ) -> tuple[bytes, str]:
        """Sintetiza ``text`` e devolve ``(bytes_do_audio, mime_type)``."""
        texto = self._validar_texto(text)
        voz = voice_id or self._voz_padrao
        mime = mime_do_formato(self._formato)

        corpo: dict[str, str] = {"text": texto, "model_id": self._modelo}
        idioma = idioma_base(language)
        # Os modelos multilingual_v2 rejeitam `language_code` (HTTP 400) e inferem o
        # idioma do próprio texto; os demais aceitam e ficam mais estáveis com ele.
        if idioma and not self._modelo.endswith("multilingual_v2"):
            corpo["language_code"] = idioma

        try:
            async with self._cliente() as cliente:
                resp = await cliente.post(
                    f"{ELEVENLABS_TTS_URL_BASE}/{voz}",
                    headers={**cabecalhos_elevenlabs(api_key), "accept": mime},
                    params={"output_format": self._formato},
                    json=corpo,
                )
        except httpx.HTTPError as exc:
            raise erro_de_rede(self.nome, exc, "sintetizar") from exc

        if resp.status_code >= 400:
            raise erro_http(self.nome, resp, api_key, "sintetizar")
        return _audio_da_resposta(self.nome, resp, mime)


class FishAudioTTS(_TTSBase):
    """Síntese via Fish Audio (`POST /v1/tts`)."""

    nome = "fishaudio"

    def __init__(
        self,
        *,
        modelo: str = FISHAUDIO_TTS_MODELO,
        voz_padrao: str | None = FISHAUDIO_VOZ_PADRAO,
        formato: str = FISHAUDIO_FORMATO_SAIDA,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: httpx.Timeout | float = TIMEOUT_PADRAO,
    ) -> None:
        super().__init__(transport=transport, timeout=timeout)
        self._modelo = modelo
        self._voz_padrao = voz_padrao
        self._formato = formato

    async def validar_chave(self, api_key: str) -> None:
        """Confere a chave sem gastar crédito (ver :func:`validar_chave_fishaudio`)."""
        await validar_chave_fishaudio(api_key, transport=self._transport)

    async def synthesize(
        self, text: str, *, language: str, api_key: str, voice_id: str | None = None
    ) -> tuple[bytes, str]:
        """Sintetiza ``text`` e devolve ``(bytes_do_audio, mime_type)``."""
        texto = self._validar_texto(text)
        voz = voice_id or self._voz_padrao
        mime = mime_do_formato(self._formato)

        corpo: dict[str, str] = {"text": texto, "format": self._formato}
        if voz:
            corpo["reference_id"] = voz

        try:
            async with self._cliente() as cliente:
                resp = await cliente.post(
                    FISHAUDIO_TTS_URL,
                    headers={
                        **cabecalhos_fishaudio(api_key),
                        "model": self._modelo,
                        "accept": mime,
                    },
                    json=corpo,
                )
        except httpx.HTTPError as exc:
            raise erro_de_rede(self.nome, exc, "sintetizar") from exc

        if resp.status_code >= 400:
            raise erro_http(self.nome, resp, api_key, "sintetizar")
        return _audio_da_resposta(self.nome, resp, mime)
