"""Voz: STT e TTS agnósticos de provedor.

Provedores suportados: ``elevenlabs`` e ``fishaudio``. Este pacote não importa nada
do resto da aplicação — as chaves do aluno chegam como parâmetro, já decifradas por
quem chama, e nunca são persistidas nem registradas em log.
"""

from collections.abc import Mapping, Sequence

from app.voice.base import STTProvider, TTSProvider, VoiceError
from app.voice.stt import (
    ChaveVozInvalida,
    ElevenLabsSTT,
    FishAudioSTT,
    validar_chave_elevenlabs,
    validar_chave_fishaudio,
)
from app.voice.tts import ElevenLabsTTS, FishAudioTTS

#: Ordem de preferência quando o aluno cadastrou mais de uma chave de voz.
PROVEDORES_VOZ: tuple[str, ...] = ("elevenlabs", "fishaudio")


def _primeiro_com_chave(chaves: Mapping[str, str], preferencia: Sequence[str]) -> str:
    """Nome do primeiro provedor de voz que tem chave não vazia cadastrada."""
    ordem = [nome for nome in preferencia if nome in PROVEDORES_VOZ]
    ordem += [nome for nome in PROVEDORES_VOZ if nome not in ordem]
    for nome in ordem:
        if chaves.get(nome):
            return nome
    raise VoiceError("voz", "Nenhum provedor de voz com chave cadastrada.")


def selecionar_stt(
    chaves: Mapping[str, str], *, preferencia: Sequence[str] = PROVEDORES_VOZ
) -> tuple[STTProvider, str]:
    """Devolve ``(adaptador_stt, api_key)`` do primeiro provedor disponível.

    ``chaves`` mapeia nome do provedor -> chave em claro. Levanta ``VoiceError``
    quando nenhum dos provedores de voz tem chave.
    """
    nome = _primeiro_com_chave(chaves, preferencia)
    adaptador: STTProvider = ElevenLabsSTT() if nome == "elevenlabs" else FishAudioSTT()
    return adaptador, chaves[nome]


def selecionar_tts(
    chaves: Mapping[str, str], *, preferencia: Sequence[str] = PROVEDORES_VOZ
) -> tuple[TTSProvider, str]:
    """Devolve ``(adaptador_tts, api_key)`` do primeiro provedor disponível.

    ``chaves`` mapeia nome do provedor -> chave em claro. Levanta ``VoiceError``
    quando nenhum dos provedores de voz tem chave.
    """
    nome = _primeiro_com_chave(chaves, preferencia)
    adaptador: TTSProvider = ElevenLabsTTS() if nome == "elevenlabs" else FishAudioTTS()
    return adaptador, chaves[nome]


__all__ = [
    "PROVEDORES_VOZ",
    "ChaveVozInvalida",
    "ElevenLabsSTT",
    "ElevenLabsTTS",
    "FishAudioSTT",
    "FishAudioTTS",
    "STTProvider",
    "TTSProvider",
    "VoiceError",
    "selecionar_stt",
    "selecionar_tts",
    "validar_chave_elevenlabs",
    "validar_chave_fishaudio",
]
