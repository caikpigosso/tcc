"""Nós do grafo de agentes. Cada nó é ``async (state, config) -> dict``."""

from app.agents.nodes.correction import detectar_erro, gerar_correcao
from app.agents.nodes.fallback import transcrever_traduzir
from app.agents.nodes.intent import classificar_intencao
from app.agents.nodes.materials import registrar_url
from app.agents.nodes.output import formatar_saida
from app.agents.nodes.rag_retrieve import recuperar_contexto
from app.agents.nodes.responder import gerar_resposta
from app.agents.nodes.scheduling import extrair_agendamento
from app.agents.nodes.session import encerrar_sessao

__all__ = [
    "classificar_intencao",
    "detectar_erro",
    "encerrar_sessao",
    "extrair_agendamento",
    "formatar_saida",
    "gerar_correcao",
    "gerar_resposta",
    "recuperar_contexto",
    "registrar_url",
    "transcrever_traduzir",
]
