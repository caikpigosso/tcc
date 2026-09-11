"""Webhook de recebimento da Meta Cloud API (RF01).

Contrato com a Meta: **responder 200 em poucos segundos**. Se a resposta demora
ou falha, a plataforma reenvia o mesmo evento. Por isso o handler faz apenas o
barato e determinístico — validar a assinatura e extrair as mensagens — e joga o
turno (LLM, banco, envio) para uma ``BackgroundTask``, que roda depois que a
resposta já foi entregue. O reenvio que ainda assim acontecer é neutralizado
pela idempotência do runner (``whatsapp_message_id``).

Tudo que toca o mundo externo chega por :class:`DependenciasWebhook`, uma
dependência do FastAPI — nos testes basta sobrescrevê-la.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import partial
from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.delivery import registrar_entrega
from app.agents.runner import ChavesAluno, ServicosTurno, carregar_chaves, processar_turno
from app.config import get_settings
from app.db import SessionLocal, Usuario
from app.observabilidade import escopo_correlacao
from app.voice import STTProvider, TTSProvider, VoiceError, selecionar_stt
from app.whatsapp.client import ClienteMensagens, WhatsAppClient, enviar_respostas

log = logging.getLogger(__name__)

router = APIRouter(prefix="/webhook/whatsapp", tags=["whatsapp"])

MSG_SEM_STT = (
    "Ainda não consigo ouvir áudios por aqui. Pode me mandar em texto? "
    "Assim continuamos a conversa agora mesmo."
)
MSG_AUDIO_FALHOU = "Não consegui entender esse áudio. Pode repetir ou escrever a mensagem?"
MSG_TIPO_NAO_SUPORTADO = (
    "Por enquanto eu entendo mensagens de texto e áudio. Pode mandar de uma dessas formas?"
)

_SO_DIGITOS = re.compile(r"\D")


# --------------------------------------------------------------------- dependências
@dataclass
class DependenciasWebhook:
    """Colaboradores externos do webhook — substituídos por dublês nos testes.

    ``stt`` e ``tts`` são **overrides**: em ``None``, o adaptador de voz sai das
    chaves que o aluno cadastrou (``app.voice.selecionar_stt/selecionar_tts``).
    """

    abrir_sessao: Callable[[], AsyncSession] = SessionLocal
    cliente: ClienteMensagens | None = None
    stt: STTProvider | None = None
    tts: TTSProvider | None = None
    servicos: ServicosTurno | None = None

    def obter_cliente(self) -> ClienteMensagens:
        return self.cliente if self.cliente is not None else WhatsAppClient(get_settings())


def dependencias() -> DependenciasWebhook:
    """Dependência FastAPI com os colaboradores reais."""
    return DependenciasWebhook()


Deps = Annotated[DependenciasWebhook, Depends(dependencias)]


# ------------------------------------------------------------------------ assinatura
def assinatura_valida(app_secret: str, corpo: bytes, header: str | None) -> bool:
    """Valida ``X-Hub-Signature-256`` (HMAC-SHA256 do corpo com o app secret)."""
    if not header or not header.startswith("sha256="):
        return False
    esperado = hmac.new(app_secret.encode(), corpo, hashlib.sha256).hexdigest()
    return hmac.compare_digest(esperado, header[len("sha256=") :])


# ---------------------------------------------------------------------- parsing
@dataclass(frozen=True)
class EventoMensagem:
    """Uma mensagem recebida, já normalizada a partir do payload da Meta."""

    telefone: str
    whatsapp_message_id: str
    tipo: str  # texto | audio | outro
    texto: str = ""
    media_id: str | None = None


def _itens(dado: Any, chave: str) -> list[Mapping[str, Any]]:
    """Lista de dicionários em ``dado[chave]`` — tolerante a payload malformado."""
    if not isinstance(dado, Mapping):
        return []
    valor = dado.get(chave)
    if not isinstance(valor, list):
        return []
    return [item for item in valor if isinstance(item, Mapping)]


def extrair_mensagens(payload: Mapping[str, Any]) -> list[EventoMensagem]:
    """Extrai ``entry[].changes[].value.messages[]``.

    Eventos de status (entrega, leitura) não têm ``messages`` e simplesmente
    não produzem nenhum item.
    """
    eventos: list[EventoMensagem] = []
    for entry in _itens(payload, "entry"):
        for change in _itens(entry, "changes"):
            valor = change.get("value")
            for msg in _itens(valor, "messages"):
                evento = _evento_de(msg)
                if evento is not None:
                    eventos.append(evento)
    return eventos


def _evento_de(msg: Mapping[str, Any]) -> EventoMensagem | None:
    telefone = str(msg.get("from") or "")
    identificador = str(msg.get("id") or "")
    if not telefone or not identificador:
        return None

    tipo = str(msg.get("type") or "")
    if tipo == "text":
        corpo = msg.get("text")
        texto = str(corpo.get("body") or "") if isinstance(corpo, Mapping) else ""
        return EventoMensagem(telefone, identificador, "texto", texto=texto)
    if tipo in ("audio", "voice"):
        corpo = msg.get(tipo)
        media_id = str(corpo.get("id") or "") if isinstance(corpo, Mapping) else ""
        if not media_id:
            return None
        return EventoMensagem(telefone, identificador, "audio", media_id=media_id)
    return EventoMensagem(telefone, identificador, "outro")


def variantes_telefone(numero: str) -> list[str]:
    """Formas equivalentes do mesmo número.

    A Meta envia só dígitos com código de país e sem ``+``; o cadastro pode ter
    sido feito com ``+``. Números móveis brasileiros ainda aparecem com ou sem o
    nono dígito, então as duas grafias entram na busca.
    """
    digitos = _SO_DIGITOS.sub("", numero or "")
    if not digitos:
        return []
    variantes = {digitos, f"+{digitos}"}
    if digitos.startswith("55") and len(digitos) in (12, 13):
        ddd, corpo = digitos[2:4], digitos[4:]
        alternativo = ""
        if len(digitos) == 13 and corpo.startswith("9"):
            alternativo = f"55{ddd}{corpo[1:]}"
        elif len(digitos) == 12:
            alternativo = f"55{ddd}9{corpo}"
        if alternativo:
            variantes.update({alternativo, f"+{alternativo}"})
    return sorted(variantes)


async def usuario_por_telefone(session: AsyncSession, numero: str) -> Usuario | None:
    """Localiza o aluno pelo telefone, testando as grafias equivalentes."""
    variantes = variantes_telefone(numero)
    if not variantes:
        return None
    encontrado: Usuario | None = await session.scalar(
        select(Usuario).where(Usuario.telefone_whatsapp.in_(variantes)).limit(1)
    )
    return encontrado


# ------------------------------------------------------------------------- rotas
@router.get("")
async def verificar(
    hub_mode: str = Query(alias="hub.mode"),
    hub_token: str = Query(alias="hub.verify_token"),
    hub_challenge: str = Query(alias="hub.challenge"),
) -> str:
    """Handshake de verificação exigido pela Meta ao cadastrar o webhook."""
    settings = get_settings()
    if hub_mode == "subscribe" and hub_token == settings.whatsapp_verify_token:
        return hub_challenge
    raise HTTPException(status.HTTP_403_FORBIDDEN, "Token de verificação inválido.")


@router.post("")
async def receber(request: Request, tarefas: BackgroundTasks, deps: Deps) -> dict[str, str]:
    """Valida a assinatura, agenda o processamento e responde 200 imediatamente."""
    settings = get_settings()
    corpo = await request.body()
    if not assinatura_valida(
        settings.whatsapp_app_secret, corpo, request.headers.get("X-Hub-Signature-256")
    ):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Assinatura inválida.")

    try:
        payload = json.loads(corpo or b"{}")
    except json.JSONDecodeError:
        log.warning("Payload do webhook não é JSON válido; ignorado.")
        return {"status": "ignorado", "eventos": "0"}
    if not isinstance(payload, Mapping):
        return {"status": "ignorado", "eventos": "0"}

    eventos = extrair_mensagens(payload)
    for evento in eventos:
        tarefas.add_task(processar_evento, evento, deps)
    return {"status": "recebido", "eventos": str(len(eventos))}


# --------------------------------------------------------------------- processamento
async def processar_evento(evento: EventoMensagem, deps: DependenciasWebhook) -> None:
    """Executa o turno fora do ciclo request/response.

    Nenhuma exceção escapa: a Meta já recebeu o 200 e um erro aqui não pode
    derrubar o worker.

    Abre o próprio escopo de correlação: um POST da Meta pode trazer várias
    mensagens, e cada turno precisa do seu identificador para os eventos não se
    misturarem no log.
    """
    with escopo_correlacao():
        try:
            async with deps.abrir_sessao() as session:
                usuario = await usuario_por_telefone(session, evento.telefone)
                if usuario is None:
                    log.info("Mensagem de telefone não cadastrado; ignorada.")
                    return
                await _atender(session, usuario, evento, deps)
        except Exception:
            log.exception("Falha ao processar evento do WhatsApp.")


async def _atender(
    session: AsyncSession, usuario: Usuario, evento: EventoMensagem, deps: DependenciasWebhook
) -> None:
    cliente = deps.obter_cliente()
    chaves = await carregar_chaves(session, usuario)

    if evento.tipo == "outro":
        await cliente.send_text(usuario.telefone_whatsapp, MSG_TIPO_NAO_SUPORTADO)
        return

    texto, url_audio = evento.texto, None
    if evento.tipo == "audio":
        stt = deps.stt if deps.stt is not None else stt_do_aluno(chaves)
        aviso, texto = await _transcrever(cliente, usuario, evento, stt, chaves)
        if aviso is not None:
            # RF01 §3: transcrição ausente ou vazia não invoca o grafo.
            await cliente.send_text(usuario.telefone_whatsapp, aviso)
            return
        url_audio = f"whatsapp:{evento.media_id}"

    if not texto.strip():
        return

    respostas = await processar_turno(
        session,
        usuario,
        texto=texto,
        era_audio=evento.tipo == "audio",
        whatsapp_message_id=evento.whatsapp_message_id,
        url_audio=url_audio,
        servicos=deps.servicos,
    )
    await enviar_respostas(
        cliente,
        usuario.telefone_whatsapp,
        respostas,
        tts=deps.tts,
        chaves_voz=chaves.voz,
        on_sent=partial(registrar_entrega, session),
    )


def stt_do_aluno(chaves: ChavesAluno) -> STTProvider | None:
    """Adaptador de STT do primeiro provedor de voz que o aluno cadastrou."""
    if not chaves.voz:
        return None
    try:
        adaptador, _ = selecionar_stt(chaves.voz)
    except VoiceError:
        return None
    return adaptador


async def _transcrever(
    cliente: ClienteMensagens,
    usuario: Usuario,
    evento: EventoMensagem,
    stt: STTProvider | None,
    chaves: ChavesAluno,
) -> tuple[str | None, str]:
    """Baixa a mídia e transcreve. Retorna ``(aviso_ao_aluno, texto)``.

    ``aviso_ao_aluno`` vem preenchido quando não dá para seguir: sem adaptador
    de STT (ou sem chave de voz do aluno) e quando a transcrição falha ou volta
    vazia.
    """
    chave = chaves.chave_de(getattr(stt, "nome", None))
    if stt is None or not chave or not evento.media_id:
        return MSG_SEM_STT, ""
    try:
        audio, mime = await cliente.download_media(evento.media_id)
        texto = await stt.transcribe(audio, mime, language="", api_key=chave)
    except Exception as exc:
        log.warning("Falha ao transcrever áudio (%s).", type(exc).__name__)
        return MSG_AUDIO_FALHOU, ""
    texto = texto.strip()
    return (None, texto) if texto else (MSG_AUDIO_FALHOU, "")
