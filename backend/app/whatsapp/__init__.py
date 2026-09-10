"""Integração com WhatsApp (Meta Cloud API)."""

from app.whatsapp.client import (
    ClienteMensagens,
    WhatsAppClient,
    WhatsAppError,
    enviar_respostas,
    tts_do_aluno,
)
from app.whatsapp.webhook import (
    DependenciasWebhook,
    EventoMensagem,
    assinatura_valida,
    dependencias,
    extrair_mensagens,
    processar_evento,
    router,
    stt_do_aluno,
    usuario_por_telefone,
    variantes_telefone,
)

__all__ = [
    "ClienteMensagens",
    "DependenciasWebhook",
    "EventoMensagem",
    "WhatsAppClient",
    "WhatsAppError",
    "assinatura_valida",
    "dependencias",
    "enviar_respostas",
    "extrair_mensagens",
    "processar_evento",
    "router",
    "stt_do_aluno",
    "tts_do_aluno",
    "usuario_por_telefone",
    "variantes_telefone",
]
