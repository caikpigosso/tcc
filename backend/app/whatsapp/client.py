"""Cliente da Meta Cloud API: envio de texto/áudio e download de mídia (RF01).

Única fronteira com a API da Meta. O token de acesso vive só no header montado
no construtor — nunca é logado nem devolvido em mensagem de erro.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any, Protocol, runtime_checkable

import httpx

from app.agents.state import Resposta, TipoResposta
from app.config import Settings
from app.voice import TTSProvider, VoiceError, selecionar_tts
from app.voice.preferences import PerfilVoz
from app.voice.stt import extensao_para, tipo_base
from app.voice.tts import ElevenLabsTTS, FishAudioTTS

log = logging.getLogger(__name__)

_TIMEOUT = 30.0


class WhatsAppError(Exception):
    """Falha ao enviar/baixar mídia."""


@runtime_checkable
class ClienteMensagens(Protocol):
    """Contrato de envio usado pelo webhook e pelo scheduler.

    Programar contra este protocolo (e não contra :class:`WhatsAppClient`) é o
    que permite testar os dois sem tocar na rede.
    """

    async def send_text(self, to: str, text: str) -> str: ...

    async def send_audio(self, to: str, audio: bytes, mime: str) -> str: ...

    async def download_media(self, media_id: str) -> tuple[bytes, str]: ...


def _garantir_ok(resp: httpx.Response, acao: str) -> None:
    """Traduz resposta de erro da Meta em :class:`WhatsAppError`."""
    if resp.status_code >= 400:
        raise WhatsAppError(f"{acao}: HTTP {resp.status_code} — {resp.text[:200]}")


class WhatsAppClient:
    def __init__(self, settings: Settings) -> None:
        self._base = f"https://graph.facebook.com/{settings.whatsapp_api_version}"
        self._phone_id = settings.whatsapp_phone_number_id
        self._headers = {"Authorization": f"Bearer {settings.whatsapp_access_token}"}

    async def send_text(self, to: str, text: str) -> str:
        payload = {
            "messaging_product": "whatsapp",
            "to": to,
            "type": "text",
            "text": {"body": text},
        }
        return await self._post("messages", payload)

    async def send_audio(self, to: str, audio: bytes, mime: str) -> str:
        """Sobe o áudio para a Meta e envia a mensagem referenciando o ``media_id``.

        O ``mime`` vem do TTS e é repassado tal e qual: é ele que decide como a
        mensagem aparece no aparelho do aluno. ``audio/ogg; codecs=opus`` vira
        mensagem de voz (bolha com forma de onda); MP3 e companhia chegam como
        anexo de áudio comum. Não há flag para forçar isso — o formato é o que
        manda —, então nada de converter ou fixar o mime aqui.
        """
        media_id = await self.upload_media(audio, mime)
        payload = {
            "messaging_product": "whatsapp",
            "to": to,
            "type": "audio",
            "audio": {"id": media_id},
        }
        return await self._post("messages", payload)

    async def upload_media(self, conteudo: bytes, mime: str) -> str:
        """``POST /{phone_id}/media`` (multipart). Retorna o ``media_id``.

        A Meta quer o mime sem parâmetros (``audio/ogg``, não
        ``audio/ogg; codecs=opus``) e recusa arquivo cuja extensão não combine
        com o conteúdo.
        """
        base = tipo_base(mime)
        arquivo = f"audio{extensao_para(mime)}"
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            resp = await client.post(
                f"{self._base}/{self._phone_id}/media",
                headers=self._headers,
                data={"messaging_product": "whatsapp", "type": base},
                files={"file": (arquivo, conteudo, base)},
            )
        _garantir_ok(resp, "upload de mídia")
        media_id = str(resp.json().get("id") or "")
        if not media_id:
            raise WhatsAppError("upload de mídia: a Meta não devolveu o id do arquivo.")
        return media_id

    async def download_media(self, media_id: str) -> tuple[bytes, str]:
        """Resolve a URL temporária do ``media_id`` e baixa o conteúdo.

        A URL devolvida pela Meta também exige o header ``Authorization``.
        """
        async with httpx.AsyncClient(timeout=_TIMEOUT, follow_redirects=True) as client:
            meta = await client.get(f"{self._base}/{media_id}", headers=self._headers)
            _garantir_ok(meta, "consulta de mídia")
            dados = meta.json()
            url = str(dados.get("url") or "")
            mime = str(dados.get("mime_type") or "application/octet-stream")
            if not url:
                raise WhatsAppError("consulta de mídia: a Meta não devolveu a URL do arquivo.")
            binario = await client.get(url, headers=self._headers)
            _garantir_ok(binario, "download de mídia")
        return binario.content, mime

    async def _post(self, path: str, payload: dict[str, Any]) -> str:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.post(
                f"{self._base}/{self._phone_id}/{path}", json=payload, headers=self._headers
            )
        if resp.status_code >= 400:
            raise WhatsAppError(f"HTTP {resp.status_code}: {resp.text[:200]}")
        data = resp.json()
        return str(data.get("messages", [{}])[0].get("id", ""))


def tts_do_aluno(chaves_voz: Mapping[str, str] | None) -> TTSProvider | None:
    """Adaptador de TTS do primeiro provedor de voz que o aluno cadastrou."""
    if not chaves_voz:
        return None
    try:
        adaptador, _ = selecionar_tts(chaves_voz)
    except VoiceError:
        return None
    return adaptador


def tts_do_perfil(perfil: PerfilVoz) -> TTSProvider:
    adaptadores: dict[str, type[FishAudioTTS] | type[ElevenLabsTTS]] = {
        "fishaudio": FishAudioTTS,
        "elevenlabs": ElevenLabsTTS,
    }
    return adaptadores[perfil.provedor](modelo=perfil.modelo, voz_padrao=perfil.voice_id)


async def enviar_respostas(
    cliente: ClienteMensagens,
    telefone: str,
    respostas: Sequence[Resposta],
    *,
    tts: TTSProvider | None = None,
    chaves_voz: Mapping[str, str] | None = None,
    idioma: str = "",
    on_sent: Callable[[Resposta, TipoResposta, str], Awaitable[None]] | None = None,
) -> list[str]:
    """Entrega as respostas em ordem, com detecção automática de idioma por padrão.

    ``tts`` é um override (útil em teste); sem ele, o adaptador sai das chaves de
    voz que o aluno cadastrou. Resposta de tipo ``audio`` só vira áudio de
    verdade quando há adaptador **e** chave para ele — caso contrário o texto que
    seria sintetizado é enviado como mensagem de texto, e o aluno continua a
    conversa, só que escrita.
    """
    tts_legado = tts
    if tts_legado is None and any(not r.voz_configurada and r.tipo == "audio" for r in respostas):
        tts_legado = tts_do_aluno(chaves_voz)
    chave = (chaves_voz or {}).get(tts_legado.nome) if tts_legado is not None else None
    enviados: list[str] = []
    for resposta in respostas:
        tipo: TipoResposta = "correcao" if resposta.tipo == "correcao" else "texto"
        identificador: str | None = None
        adaptador = tts_legado
        chave_segmento = chave
        idioma_segmento = idioma
        voz_segmento: str | None = None
        if resposta.voz_configurada:
            perfil = resposta.perfil_voz
            chave_segmento = (chaves_voz or {}).get(perfil.provedor) if perfil else None
            adaptador = tts_do_perfil(perfil) if perfil and chave_segmento else None
            idioma_segmento = resposta.idioma or ""
            voz_segmento = perfil.voice_id if perfil else None
        if resposta.tipo == "audio" and adaptador is not None and chave_segmento:
            try:
                if resposta.voz_configurada:
                    audio, mime = await adaptador.synthesize(
                        resposta.texto,
                        language=idioma_segmento,
                        api_key=chave_segmento,
                        voice_id=voz_segmento,
                    )
                else:
                    audio, mime = await adaptador.synthesize(
                        resposta.texto, language=idioma_segmento, api_key=chave_segmento
                    )
            except Exception as exc:
                log.warning("TTS indisponível (%s); enviando em texto.", type(exc).__name__)
            else:
                identificador = await cliente.send_audio(telefone, audio, mime)
                tipo = "audio"
        if identificador is None:
            identificador = await cliente.send_text(telefone, resposta.texto)
        if not identificador.strip():
            raise WhatsAppError("Envio sem identificador de confirmação do transporte.")
        if on_sent is not None:
            await on_sent(resposta, tipo, identificador)
        enviados.append(identificador)
    return enviados
