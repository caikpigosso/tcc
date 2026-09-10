"""Testes dos adaptadores de voz (STT/TTS) — RF01 e RF03.

Nenhum teste toca a rede: todas as requisições passam por ``httpx.MockTransport``,
injetado pelo parâmetro ``transport`` dos adaptadores.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable

import httpx
import pytest

from app.voice import (
    ElevenLabsSTT,
    ElevenLabsTTS,
    FishAudioSTT,
    FishAudioTTS,
    VoiceError,
    selecionar_stt,
    selecionar_tts,
)
from app.voice.tts import ELEVENLABS_VOZ_PADRAO, MIME_MP3, MIME_OPUS

CHAVE = "sk-chave-secreta-do-aluno-123456"
AUDIO_OGG = b"OggS\x00\x02fake-opus-payload"
MIME_WHATSAPP = "audio/ogg; codecs=opus"
MP3 = b"ID3\x03\x00\x00\x00fake-mp3-payload"
OPUS = b"OggS\x00\x02fake-opus-payload"


# ------------------------------------------------------------------ utilitários
class Espiao:
    """Guarda as requisições que passaram pelo transporte falso."""

    def __init__(self) -> None:
        self.requisicoes: list[httpx.Request] = []

    @property
    def ultima(self) -> httpx.Request:
        assert self.requisicoes, "nenhuma requisição HTTP foi feita"
        return self.requisicoes[-1]


@pytest.fixture
def espiao() -> Espiao:
    return Espiao()


@pytest.fixture
def transporte(espiao: Espiao) -> Callable[..., httpx.MockTransport]:
    """Fábrica de ``MockTransport``: recebe a resposta (ou exceção) a devolver."""

    def _fazer(resposta: httpx.Response | Exception) -> httpx.MockTransport:
        def _handler(request: httpx.Request) -> httpx.Response:
            request.read()  # materializa o corpo para as asserções
            espiao.requisicoes.append(request)
            if isinstance(resposta, Exception):
                raise resposta
            return resposta

        return httpx.MockTransport(_handler)

    return _fazer


def campo_multipart(request: httpx.Request, nome: str) -> str | None:
    """Valor de um campo escalar do corpo multipart, ou ``None`` se ausente."""
    padrao = re.compile(
        rb'name="' + re.escape(nome.encode()) + rb'"\r\n\r\n(.*?)\r\n--',
        re.DOTALL,
    )
    achado = padrao.search(request.content)
    return achado.group(1).decode() if achado else None


def corpo_json(request: httpx.Request) -> dict:
    """Corpo JSON da requisição, já desserializado."""
    return json.loads(request.content)


# ------------------------------------------------------------------- STT feliz
async def test_stt_elevenlabs_extrai_texto(transporte, espiao) -> None:
    resposta = httpx.Response(200, json={"language_code": "en", "text": "  Hello world!  "})
    stt = ElevenLabsSTT(transport=transporte(resposta))

    texto = await stt.transcribe(AUDIO_OGG, MIME_WHATSAPP, language="en", api_key=CHAVE)

    assert texto == "Hello world!"
    req = espiao.ultima
    assert str(req.url) == "https://api.elevenlabs.io/v1/speech-to-text"
    assert req.headers["xi-api-key"] == CHAVE
    assert campo_multipart(req, "model_id") == "scribe_v1"


async def test_stt_fishaudio_extrai_texto(transporte, espiao) -> None:
    resposta = httpx.Response(200, json={"text": "Bom dia", "duration": 1.2, "segments": []})
    stt = FishAudioSTT(transport=transporte(resposta))

    texto = await stt.transcribe(AUDIO_OGG, MIME_WHATSAPP, language="pt-BR", api_key=CHAVE)

    assert texto == "Bom dia"
    req = espiao.ultima
    assert str(req.url) == "https://api.fish.audio/v1/asr"
    assert req.headers["authorization"] == f"Bearer {CHAVE}"


# ------------------------------------------------- mime do WhatsApp no multipart
@pytest.mark.parametrize(
    ("classe", "campo_arquivo"),
    [(ElevenLabsSTT, "file"), (FishAudioSTT, "audio")],
)
async def test_stt_propaga_mime_do_whatsapp_com_extensao_coerente(
    transporte, espiao, classe, campo_arquivo
) -> None:
    stt = classe(transport=transporte(httpx.Response(200, json={"text": "ok"})))

    await stt.transcribe(AUDIO_OGG, MIME_WHATSAPP, language="en", api_key=CHAVE)

    corpo = espiao.ultima.content
    assert f'name="{campo_arquivo}"; filename="audio.ogg"'.encode() in corpo
    assert b"Content-Type: audio/ogg; codecs=opus" in corpo
    assert AUDIO_OGG in corpo


@pytest.mark.parametrize(
    ("mime", "esperado"),
    [
        ("audio/ogg; codecs=opus", "audio.ogg"),
        ("audio/mpeg", "audio.mp3"),
        ("audio/mp4", "audio.m4a"),
        ("audio/amr", "audio.amr"),
        ("audio/x-wav", "audio.wav"),
    ],
)
async def test_stt_extensao_acompanha_o_mime(transporte, espiao, mime, esperado) -> None:
    stt = ElevenLabsSTT(transport=transporte(httpx.Response(200, json={"text": "ok"})))

    await stt.transcribe(AUDIO_OGG, mime, language="en", api_key=CHAVE)

    assert f'filename="{esperado}"'.encode() in espiao.ultima.content


# -------------------------------------------------------------- idioma repassado
@pytest.mark.parametrize(
    ("classe", "campo", "idioma", "esperado"),
    [
        (ElevenLabsSTT, "language_code", "en", "en"),
        (ElevenLabsSTT, "language_code", "pt-BR", "pt"),
        (FishAudioSTT, "language", "en", "en"),
        (FishAudioSTT, "language", "pt-BR", "pt"),
    ],
)
async def test_stt_repassa_idioma(transporte, espiao, classe, campo, idioma, esperado) -> None:
    stt = classe(transport=transporte(httpx.Response(200, json={"text": "ok"})))

    await stt.transcribe(AUDIO_OGG, MIME_WHATSAPP, language=idioma, api_key=CHAVE)

    assert campo_multipart(espiao.ultima, campo) == esperado


# ------------------------------------------------------------------- TTS feliz
async def test_tts_elevenlabs_devolve_audio_e_mime(transporte, espiao) -> None:
    resposta = httpx.Response(200, content=OPUS, headers={"content-type": "audio/ogg"})
    tts = ElevenLabsTTS(transport=transporte(resposta))

    audio, mime = await tts.synthesize("How are you?", language="en", api_key=CHAVE)

    assert audio == OPUS
    assert mime == MIME_OPUS
    req = espiao.ultima
    assert req.url.path == f"/v1/text-to-speech/{ELEVENLABS_VOZ_PADRAO}"
    assert req.url.params["output_format"] == "opus_48000_64"
    assert req.headers["xi-api-key"] == CHAVE
    corpo = corpo_json(req)
    assert corpo["text"] == "How are you?"
    assert corpo["model_id"] == "eleven_multilingual_v2"
    # multilingual_v2 rejeita `language_code`; o adaptador não pode enviá-lo.
    assert "language_code" not in corpo


async def test_tts_elevenlabs_usa_voice_id_informado(transporte, espiao) -> None:
    resposta = httpx.Response(200, content=MP3, headers={"content-type": "audio/mpeg"})
    tts = ElevenLabsTTS(transport=transporte(resposta))

    await tts.synthesize("oi", language="pt-BR", api_key=CHAVE, voice_id="VOZ-DO-ALUNO")

    assert espiao.ultima.url.path == "/v1/text-to-speech/VOZ-DO-ALUNO"


async def test_tts_fishaudio_devolve_audio_e_mime(transporte, espiao) -> None:
    resposta = httpx.Response(200, content=OPUS, headers={"content-type": "audio/ogg"})
    tts = FishAudioTTS(transport=transporte(resposta))

    audio, mime = await tts.synthesize("Bom dia", language="pt-BR", api_key=CHAVE)

    assert audio == OPUS
    assert mime == MIME_OPUS
    req = espiao.ultima
    assert str(req.url) == "https://api.fish.audio/v1/tts"
    assert req.headers["authorization"] == f"Bearer {CHAVE}"
    assert req.headers["model"] == "s2-pro"
    corpo = corpo_json(req)
    assert corpo["text"] == "Bom dia"
    assert corpo["format"] == "opus"
    # Sem voz padrão configurada, `reference_id` não vai no corpo.
    assert "reference_id" not in corpo


async def test_tts_formato_configuravel_muda_mime(transporte, espiao) -> None:
    """O formato é parametrizável: pedindo MP3, o mime devolvido acompanha."""
    resposta = httpx.Response(200, content=MP3, headers={"content-type": "audio/mpeg"})
    tts = ElevenLabsTTS(formato="mp3_44100_128", transport=transporte(resposta))

    audio, mime = await tts.synthesize("oi", language="en", api_key=CHAVE)

    assert audio == MP3
    assert mime == MIME_MP3
    assert espiao.ultima.url.params["output_format"] == "mp3_44100_128"


async def test_tts_fishaudio_usa_reference_id_quando_informado(transporte, espiao) -> None:
    resposta = httpx.Response(200, content=MP3, headers={"content-type": "audio/mpeg"})
    tts = FishAudioTTS(transport=transporte(resposta))

    await tts.synthesize("oi", language="pt-BR", api_key=CHAVE, voice_id="voz-fish")

    assert corpo_json(espiao.ultima)["reference_id"] == "voz-fish"


async def test_tts_elevenlabs_envia_idioma_em_modelo_que_aceita(transporte, espiao) -> None:
    resposta = httpx.Response(200, content=MP3, headers={"content-type": "audio/mpeg"})
    tts = ElevenLabsTTS(modelo="eleven_turbo_v2_5", transport=transporte(resposta))

    await tts.synthesize("oi", language="pt-BR", api_key=CHAVE)

    assert corpo_json(espiao.ultima)["language_code"] == "pt"


async def test_tts_mime_acompanha_o_formato_pedido(transporte, espiao) -> None:
    resposta = httpx.Response(200, content=b"OggS-opus", headers={"content-type": "audio/ogg"})
    tts = ElevenLabsTTS(formato="opus_48000_64", transport=transporte(resposta))

    _, mime = await tts.synthesize("hi", language="en", api_key=CHAVE)

    assert mime == "audio/ogg; codecs=opus"
    assert espiao.ultima.url.params["output_format"] == "opus_48000_64"


# ---------------------------------------------------------------- erros de HTTP
@pytest.mark.parametrize("classe", [ElevenLabsSTT, FishAudioSTT])
@pytest.mark.parametrize("status", [401, 500])
async def test_stt_http_erro_vira_voice_error_sem_vazar_chave(transporte, classe, status) -> None:
    corpo = {"detail": {"status": "invalid_api_key", "message": "Chave inválida."}}
    stt = classe(transport=transporte(httpx.Response(status, json=corpo)))

    with pytest.raises(VoiceError) as exc:
        await stt.transcribe(AUDIO_OGG, MIME_WHATSAPP, language="en", api_key=CHAVE)

    assert CHAVE not in str(exc.value)
    assert str(status) in str(exc.value)
    assert "Chave inválida." in str(exc.value)


@pytest.mark.parametrize("classe", [ElevenLabsTTS, FishAudioTTS])
@pytest.mark.parametrize("status", [401, 500])
async def test_tts_http_erro_vira_voice_error_sem_vazar_chave(transporte, classe, status) -> None:
    tts = classe(transport=transporte(httpx.Response(status, json={"message": "Sem crédito."})))

    with pytest.raises(VoiceError) as exc:
        await tts.synthesize("olá", language="pt-BR", api_key=CHAVE)

    assert CHAVE not in str(exc.value)
    assert str(status) in str(exc.value)
    assert "Sem crédito." in str(exc.value)


async def test_erro_que_ecoa_a_chave_e_sanitizado(transporte) -> None:
    corpo = {"message": f"API key {CHAVE} is invalid"}
    stt = ElevenLabsSTT(transport=transporte(httpx.Response(401, json=corpo)))

    with pytest.raises(VoiceError) as exc:
        await stt.transcribe(AUDIO_OGG, MIME_WHATSAPP, language="en", api_key=CHAVE)

    assert CHAVE not in str(exc.value)
    assert "***" in str(exc.value)


async def test_erro_com_corpo_binario_nao_e_despejado(transporte) -> None:
    resposta = httpx.Response(
        500, content=b"\x00\xff" * 5000, headers={"content-type": "application/octet-stream"}
    )
    tts = ElevenLabsTTS(transport=transporte(resposta))

    with pytest.raises(VoiceError) as exc:
        await tts.synthesize("olá", language="pt-BR", api_key=CHAVE)

    assert len(str(exc.value)) < 120


async def test_erro_html_longo_e_truncado(transporte) -> None:
    html = "<html><body>" + ("gateway timeout " * 500) + "</body></html>"
    resposta = httpx.Response(502, text=html, headers={"content-type": "text/html"})
    stt = FishAudioSTT(transport=transporte(resposta))

    with pytest.raises(VoiceError) as exc:
        await stt.transcribe(AUDIO_OGG, MIME_WHATSAPP, language="en", api_key=CHAVE)

    assert len(str(exc.value)) < 300


# ------------------------------------------------------------- rede / timeout
@pytest.mark.parametrize(
    "falha",
    [httpx.ConnectTimeout("estourou"), httpx.ReadTimeout("estourou"), httpx.ConnectError("caiu")],
)
async def test_stt_falha_de_rede_vira_voice_error(transporte, falha) -> None:
    stt = ElevenLabsSTT(transport=transporte(falha))

    with pytest.raises(VoiceError) as exc:
        await stt.transcribe(AUDIO_OGG, MIME_WHATSAPP, language="en", api_key=CHAVE)

    assert CHAVE not in str(exc.value)
    assert "elevenlabs" in str(exc.value)


@pytest.mark.parametrize("falha", [httpx.ReadTimeout("estourou"), httpx.ConnectError("caiu")])
async def test_tts_falha_de_rede_vira_voice_error(transporte, falha) -> None:
    tts = FishAudioTTS(transport=transporte(falha))

    with pytest.raises(VoiceError) as exc:
        await tts.synthesize("olá", language="pt-BR", api_key=CHAVE)

    assert CHAVE not in str(exc.value)
    assert "fishaudio" in str(exc.value)


# ------------------------------------------------------ entradas vazias (sem HTTP)
@pytest.mark.parametrize("classe", [ElevenLabsSTT, FishAudioSTT])
async def test_stt_audio_vazio_falha_sem_chamada_http(transporte, espiao, classe) -> None:
    stt = classe(transport=transporte(httpx.Response(200, json={"text": "nunca"})))

    with pytest.raises(VoiceError, match="vazio"):
        await stt.transcribe(b"", MIME_WHATSAPP, language="en", api_key=CHAVE)

    assert espiao.requisicoes == []


@pytest.mark.parametrize("classe", [ElevenLabsTTS, FishAudioTTS])
@pytest.mark.parametrize("texto", ["", "   \n\t "])
async def test_tts_texto_vazio_falha_sem_chamada_http(transporte, espiao, classe, texto) -> None:
    tts = classe(transport=transporte(httpx.Response(200, content=MP3)))

    with pytest.raises(VoiceError, match="vazio"):
        await tts.synthesize(texto, language="en", api_key=CHAVE)

    assert espiao.requisicoes == []


# ------------------------------------------------------------ respostas inválidas
@pytest.mark.parametrize(
    "resposta",
    [
        httpx.Response(200, json={"text": "   "}),
        httpx.Response(200, json={"duration": 1.0}),
        httpx.Response(200, json=["nao", "e", "objeto"]),
        httpx.Response(200, content=b"nada de json", headers={"content-type": "text/plain"}),
    ],
)
async def test_stt_resposta_malformada_vira_voice_error(transporte, resposta) -> None:
    stt = ElevenLabsSTT(transport=transporte(resposta))

    with pytest.raises(VoiceError):
        await stt.transcribe(AUDIO_OGG, MIME_WHATSAPP, language="en", api_key=CHAVE)


async def test_tts_audio_vazio_do_provedor_vira_voice_error(transporte) -> None:
    resposta = httpx.Response(200, content=b"", headers={"content-type": "audio/mpeg"})
    tts = ElevenLabsTTS(transport=transporte(resposta))

    with pytest.raises(VoiceError, match="vazio"):
        await tts.synthesize("hi", language="en", api_key=CHAVE)


async def test_tts_json_no_lugar_do_audio_vira_voice_error(transporte) -> None:
    tts = FishAudioTTS(transport=transporte(httpx.Response(200, json={"status": "queued"})))

    with pytest.raises(VoiceError, match="JSON"):
        await tts.synthesize("hi", language="en", api_key=CHAVE)


# --------------------------------------------------------------- seleção por chave
def test_selecionar_respeita_preferencia_e_chaves_disponiveis() -> None:
    stt, chave = selecionar_stt({"fishaudio": "k-fish"})
    assert stt.nome == "fishaudio"
    assert chave == "k-fish"

    tts, chave = selecionar_tts({"elevenlabs": "k-11", "fishaudio": "k-fish"})
    assert tts.nome == "elevenlabs"
    assert chave == "k-11"

    tts, _ = selecionar_tts(
        {"elevenlabs": "k-11", "fishaudio": "k-fish"}, preferencia=["fishaudio"]
    )
    assert tts.nome == "fishaudio"


def test_selecionar_ignora_chave_vazia_e_provedor_desconhecido() -> None:
    stt, chave = selecionar_stt({"elevenlabs": "", "fishaudio": "k-fish", "openai": "k-oa"})
    assert stt.nome == "fishaudio"
    assert chave == "k-fish"


def test_selecionar_sem_chave_levanta_voice_error() -> None:
    with pytest.raises(VoiceError, match="Nenhum provedor de voz"):
        selecionar_stt({"openai": "k-oa", "elevenlabs": ""})
    with pytest.raises(VoiceError, match="Nenhum provedor de voz"):
        selecionar_tts({})
