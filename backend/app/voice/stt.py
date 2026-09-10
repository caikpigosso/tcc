"""Adaptadores de transcrição (STT): ElevenLabs Scribe e Fish Audio.

Ambos os adaptadores falam HTTP direto com `httpx` — nenhum SDK de provedor entra
no projeto. A chave do aluno chega em claro pelo parâmetro ``api_key``, é usada
apenas no cabeçalho da requisição e **nunca** é registrada em log ou embutida em
mensagem de erro (ver ``_sanitizar``).
"""

from __future__ import annotations

import httpx

from app.voice.base import VoiceError

# --------------------------------------------------------------------- ajustes
# Transcrição de áudio é lenta: o timeout de leitura precisa acomodar dezenas de
# segundos, enquanto a conexão em si deve falhar rápido.
TIMEOUT_PADRAO = httpx.Timeout(120.0, connect=10.0)

ELEVENLABS_STT_URL = "https://api.elevenlabs.io/v1/speech-to-text"
ELEVENLABS_STT_MODELO = "scribe_v1"

FISHAUDIO_STT_URL = "https://api.fish.audio/v1/asr"

# Quanto do corpo de erro do provedor entra na mensagem de VoiceError.
LIMITE_CORPO_ERRO = 200

# Extensão coerente com o mime é obrigatória: os dois provedores devolvem HTTP 400
# quando o nome do arquivo no multipart não bate com o conteúdo. O WhatsApp entrega
# áudio como "audio/ogg; codecs=opus".
_EXTENSOES = {
    "audio/ogg": ".ogg",
    "audio/opus": ".ogg",
    "audio/vorbis": ".ogg",
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/mp4": ".m4a",
    "audio/m4a": ".m4a",
    "audio/x-m4a": ".m4a",
    "audio/aac": ".aac",
    "audio/amr": ".amr",
    "audio/wav": ".wav",
    "audio/wave": ".wav",
    "audio/x-wav": ".wav",
    "audio/vnd.wave": ".wav",
    "audio/webm": ".webm",
    "audio/flac": ".flac",
    "audio/x-flac": ".flac",
    "video/mp4": ".mp4",
}


# --------------------------------------------------------------------- helpers
def tipo_base(mime: str) -> str:
    """Descarta parâmetros do mime: ``audio/ogg; codecs=opus`` -> ``audio/ogg``."""
    return mime.split(";", 1)[0].strip().lower()


def extensao_para(mime: str) -> str:
    """Extensão de arquivo coerente com o mime recebido (com o ponto)."""
    base = tipo_base(mime)
    conhecida = _EXTENSOES.get(base)
    if conhecida:
        return conhecida
    subtipo = base.partition("/")[2].removeprefix("x-")
    return f".{subtipo}" if subtipo.isalnum() else ".bin"


def idioma_base(language: str) -> str:
    """Reduz a tag de idioma ao código ISO 639-1: ``pt-BR`` -> ``pt``.

    Os dois provedores rejeitam (ou ignoram) tags regionais completas.
    """
    return language.split("-", 1)[0].strip().lower()


def _sanitizar(texto: str, api_key: str) -> str:
    """Remove qualquer eco da chave do aluno antes de a mensagem virar exceção."""
    return texto.replace(api_key, "***") if api_key else texto


def _achatar(dados: object) -> str:
    """Procura a mensagem humana dentro de um corpo de erro JSON aninhado."""
    if isinstance(dados, str):
        return dados.strip()
    if isinstance(dados, dict):
        for chave in ("message", "detail", "error", "error_message", "msg", "description"):
            if chave in dados:
                achatado = _achatar(dados[chave])
                if achatado:
                    return achatado
        return ""
    if isinstance(dados, list):
        for item in dados:
            achatado = _achatar(item)
            if achatado:
                return achatado
    return ""


def detalhe_do_erro(resp: httpx.Response) -> str:
    """Mensagem curta extraída do corpo de erro; vazia se o corpo não for texto.

    Corpos binários ou muito grandes não são despejados — só JSON e texto simples,
    sempre truncados em ``LIMITE_CORPO_ERRO``.
    """
    tipo = tipo_base(resp.headers.get("content-type", ""))
    if tipo.endswith("json"):
        try:
            dados: object = resp.json()
        except ValueError:
            return ""
        return _achatar(dados)[:LIMITE_CORPO_ERRO]
    if tipo.startswith("text/"):
        return " ".join(resp.text.split())[:LIMITE_CORPO_ERRO]
    return ""


def erro_http(nome: str, resp: httpx.Response, api_key: str, acao: str) -> VoiceError:
    """Converte uma resposta HTTP >= 400 em ``VoiceError`` sem vazar a chave."""
    detalhe = _sanitizar(detalhe_do_erro(resp), api_key)
    sufixo = f": {detalhe}" if detalhe else "."
    return VoiceError(nome, f"HTTP {resp.status_code} ao {acao}{sufixo}")


def erro_de_rede(nome: str, exc: httpx.HTTPError, acao: str) -> VoiceError:
    """Converte timeout/falha de transporte em ``VoiceError``.

    Só o nome da classe da exceção entra na mensagem: o texto original do `httpx`
    pode conter a URL e outros dados da requisição.
    """
    if isinstance(exc, httpx.TimeoutException):
        return VoiceError(nome, f"Tempo esgotado ao {acao} ({type(exc).__name__}).")
    return VoiceError(nome, f"Falha de rede ao {acao} ({type(exc).__name__}).")


def _texto_transcrito(nome: str, resp: httpx.Response) -> str:
    """Lê o campo ``text`` da resposta JSON dos dois provedores."""
    try:
        dados: object = resp.json()
    except ValueError as exc:
        raise VoiceError(nome, "Resposta da transcrição não é JSON válido.") from exc
    if not isinstance(dados, dict):
        raise VoiceError(nome, "Resposta da transcrição em formato inesperado.")
    texto = dados.get("text")
    if not isinstance(texto, str) or not texto.strip():
        raise VoiceError(nome, "Resposta sem o campo 'text' ou com transcrição vazia.")
    return texto.strip()


class _STTBase:
    """Infraestrutura comum aos adaptadores de transcrição."""

    nome = "stt"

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

    def _validar_audio(self, audio: bytes) -> None:
        if not audio:
            raise VoiceError(self.nome, "Áudio vazio: nada a transcrever.")

    def _parte_de_arquivo(self, audio: bytes, mime: str) -> tuple[str, bytes, str]:
        """Monta a parte multipart preservando o mime recebido do WhatsApp."""
        return (f"audio{extensao_para(mime)}", audio, mime)


class ElevenLabsSTT(_STTBase):
    """Transcrição via ElevenLabs Scribe (`POST /v1/speech-to-text`)."""

    nome = "elevenlabs"

    def __init__(
        self,
        *,
        modelo: str = ELEVENLABS_STT_MODELO,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: httpx.Timeout | float = TIMEOUT_PADRAO,
    ) -> None:
        super().__init__(transport=transport, timeout=timeout)
        self._modelo = modelo

    async def transcribe(self, audio: bytes, mime: str, *, language: str, api_key: str) -> str:
        """Transcreve ``audio`` (formato indicado por ``mime``) para texto."""
        self._validar_audio(audio)

        formulario = {"model_id": self._modelo}
        idioma = idioma_base(language)
        if idioma:
            # Fixar o idioma esperado melhora bastante a acurácia em áudio curto.
            formulario["language_code"] = idioma

        try:
            async with self._cliente() as cliente:
                resp = await cliente.post(
                    ELEVENLABS_STT_URL,
                    headers={"xi-api-key": api_key},
                    data=formulario,
                    files={"file": self._parte_de_arquivo(audio, mime)},
                )
        except httpx.HTTPError as exc:
            raise erro_de_rede(self.nome, exc, "transcrever") from exc

        if resp.status_code >= 400:
            raise erro_http(self.nome, resp, api_key, "transcrever")
        return _texto_transcrito(self.nome, resp)


class FishAudioSTT(_STTBase):
    """Transcrição via Fish Audio (`POST /v1/asr`)."""

    nome = "fishaudio"

    async def transcribe(self, audio: bytes, mime: str, *, language: str, api_key: str) -> str:
        """Transcreve ``audio`` (formato indicado por ``mime``) para texto."""
        self._validar_audio(audio)

        formulario = {}
        idioma = idioma_base(language)
        if idioma:
            # Na Fish Audio o idioma é uma dica; a detecção automática continua ativa.
            formulario["language"] = idioma

        try:
            async with self._cliente() as cliente:
                resp = await cliente.post(
                    FISHAUDIO_STT_URL,
                    headers={"Authorization": f"Bearer {api_key}"},
                    data=formulario,
                    files={"audio": self._parte_de_arquivo(audio, mime)},
                )
        except httpx.HTTPError as exc:
            raise erro_de_rede(self.nome, exc, "transcrever") from exc

        if resp.status_code >= 400:
            raise erro_http(self.nome, resp, api_key, "transcrever")
        return _texto_transcrito(self.nome, resp)
