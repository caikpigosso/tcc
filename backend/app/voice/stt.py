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

# Conferir uma credencial é uma consulta de metadados, não uma geração: o aluno
# está parado na frente do formulário do dashboard esperando a resposta. Timeout
# curto de propósito — bem menor que o TIMEOUT_PADRAO da síntese/transcrição.
TIMEOUT_VALIDACAO = httpx.Timeout(5.0, connect=3.0)

ELEVENLABS_STT_URL = "https://api.elevenlabs.io/v1/speech-to-text"
ELEVENLABS_STT_MODELO = "scribe_v1"

FISHAUDIO_STT_URL = "https://api.fish.audio/v1/asr"

# Endpoints só de metadados, usados exclusivamente para conferir a chave do aluno
# antes de salvá-la (RF06). Nenhum dos dois gera áudio nem consome crédito.
ELEVENLABS_CREDENCIAL_URL = "https://api.elevenlabs.io/v1/user"
FISHAUDIO_CREDENCIAL_URL = "https://api.fish.audio/wallet/self/api-credit"

# Status em que o provedor diz, sem ambiguidade, que a credencial não serve.
STATUS_CHAVE_RECUSADA = frozenset({401, 403})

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


def mensagem_http(resp: httpx.Response, api_key: str, acao: str) -> str:
    """Texto de uma falha HTTP, já sem qualquer eco da chave do aluno."""
    detalhe = _sanitizar(detalhe_do_erro(resp), api_key)
    sufixo = f": {detalhe}" if detalhe else "."
    return f"HTTP {resp.status_code} ao {acao}{sufixo}"


def erro_http(nome: str, resp: httpx.Response, api_key: str, acao: str) -> VoiceError:
    """Converte uma resposta HTTP >= 400 em ``VoiceError`` sem vazar a chave."""
    return VoiceError(nome, mensagem_http(resp, api_key, acao))


def erro_de_rede(nome: str, exc: httpx.HTTPError, acao: str) -> VoiceError:
    """Converte timeout/falha de transporte em ``VoiceError``.

    Só o nome da classe da exceção entra na mensagem: o texto original do `httpx`
    pode conter a URL e outros dados da requisição.
    """
    if isinstance(exc, httpx.TimeoutException):
        return VoiceError(nome, f"Tempo esgotado ao {acao} ({type(exc).__name__}).")
    return VoiceError(nome, f"Falha de rede ao {acao} ({type(exc).__name__}).")


# ---------------------------------------------------------- conferir credencial
class ChaveVozInvalida(VoiceError):
    """O provedor de voz **recusou** a credencial (HTTP 401/403).

    Subclasse de :class:`VoiceError` de propósito: quem só precisa saber que o
    provedor falhou continua funcionando sem mudança. Quem precisa separar "a chave
    do aluno está errada" de "o provedor não respondeu" — a rota
    ``PUT /tokens/{provedor}`` — captura esta subclasse antes da base.
    """


def cabecalhos_elevenlabs(api_key: str) -> dict[str, str]:
    """Autenticação da ElevenLabs: chave crua no header ``xi-api-key``."""
    return {"xi-api-key": api_key}


def cabecalhos_fishaudio(api_key: str) -> dict[str, str]:
    """Autenticação da Fish Audio: ``Authorization: Bearer``."""
    return {"Authorization": f"Bearer {api_key}"}


async def conferir_credencial(
    nome: str,
    url: str,
    cabecalhos: dict[str, str],
    *,
    api_key: str,
    transport: httpx.AsyncBaseTransport | None = None,
    timeout: httpx.Timeout | float = TIMEOUT_VALIDACAO,
) -> None:
    """Confere ``api_key`` com um ``GET`` de metadados; não devolve nada em caso de sucesso.

    Três desfechos, porque a API REST reage diferente a cada um:

    - **chave aceita** — retorna em silêncio;
    - **chave recusada** (401/403) — levanta :class:`ChaveVozInvalida`; o problema é
      do aluno e ele consegue corrigir;
    - **inconclusivo** (timeout, falha de rede, 5xx, 429…) — levanta
      :class:`VoiceError`. Não dá para acusar a chave: o provedor é que não respondeu.
    """
    if not api_key.strip():
        raise ChaveVozInvalida(nome, "Chave vazia: nada a conferir.")

    try:
        async with httpx.AsyncClient(timeout=timeout, transport=transport) as cliente:
            resp = await cliente.get(url, headers=cabecalhos)
    except httpx.HTTPError as exc:
        raise erro_de_rede(nome, exc, "conferir a chave") from exc

    if resp.status_code < 400:
        return
    mensagem = mensagem_http(resp, api_key, "conferir a chave")
    if resp.status_code in STATUS_CHAVE_RECUSADA:
        raise ChaveVozInvalida(nome, mensagem)
    raise VoiceError(nome, mensagem)


async def validar_chave_elevenlabs(
    api_key: str, *, transport: httpx.AsyncBaseTransport | None = None
) -> None:
    """Confere a chave da ElevenLabs em ``GET /v1/user`` (só metadados da conta)."""
    await conferir_credencial(
        "elevenlabs",
        ELEVENLABS_CREDENCIAL_URL,
        cabecalhos_elevenlabs(api_key),
        api_key=api_key,
        transport=transport,
    )


async def validar_chave_fishaudio(
    api_key: str, *, transport: httpx.AsyncBaseTransport | None = None
) -> None:
    """Confere a chave da Fish Audio em ``GET /wallet/self/api-credit`` (saldo da conta).

    A Fish Audio não publica um endpoint dedicado a "validar credencial"; o de saldo
    é o mais leve que exige autenticação e devolve 401 para chave ruim (ver
    ``AGENTS.md`` deste pacote).
    """
    await conferir_credencial(
        "fishaudio",
        FISHAUDIO_CREDENCIAL_URL,
        cabecalhos_fishaudio(api_key),
        api_key=api_key,
        transport=transport,
    )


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

    async def validar_chave(self, api_key: str) -> None:
        """Confere a chave sem gastar cota (ver :func:`validar_chave_elevenlabs`)."""
        await validar_chave_elevenlabs(api_key, transport=self._transport)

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
                    headers=cabecalhos_elevenlabs(api_key),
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

    async def validar_chave(self, api_key: str) -> None:
        """Confere a chave sem gastar crédito (ver :func:`validar_chave_fishaudio`)."""
        await validar_chave_fishaudio(api_key, transport=self._transport)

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
                    headers=cabecalhos_fishaudio(api_key),
                    data=formulario,
                    files={"audio": self._parte_de_arquivo(audio, mime)},
                )
        except httpx.HTTPError as exc:
            raise erro_de_rede(self.nome, exc, "transcrever") from exc

        if resp.status_code >= 400:
            raise erro_http(self.nome, resp, api_key, "transcrever")
        return _texto_transcrito(self.nome, resp)
