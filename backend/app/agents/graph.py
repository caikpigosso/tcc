"""Construção do grafo LangGraph (ver docs/DAG.md).

Uso:
    grafo = construir_grafo()               # compilado, sem checkpointer (testes)
    grafo = construir_grafo(checkpointer)   # com PostgresSaver em produção
    saida = await grafo.ainvoke(estado, config={"configurable": {"llm": ..., "rag": ...}})
"""

from __future__ import annotations

from typing import Any

from langgraph.graph import END, START, StateGraph

from app.agents.nodes import (
    classificar_intencao,
    detectar_erro,
    encerrar_sessao,
    extrair_agendamento,
    formatar_saida,
    gerar_correcao,
    gerar_resposta,
    recuperar_contexto,
    registrar_url,
    transcrever_traduzir,
)
from app.agents.state import AgentState

# Nomes dos nós (constantes para evitar typos nas arestas e nos testes)
N_INTENCAO = "classificar_intencao"
N_AGENDAR = "extrair_agendamento"
N_TRADUZIR = "transcrever_traduzir"
N_URL = "registrar_url"
N_ENCERRAR = "encerrar_sessao"
N_DETECTAR = "detectar_erro"
N_CORRIGIR = "gerar_correcao"
N_RAG = "recuperar_contexto"
N_RESPONDER = "gerar_resposta"
N_SAIDA = "formatar_saida"


def _rotear_por_intencao(state: AgentState) -> str:
    """Aresta condicional após ``classificar_intencao``."""
    if state.get("modo") == "proativo":
        return N_RAG
    return {
        "agendar": N_AGENDAR,
        "nao_entendi": N_TRADUZIR,
        "enviar_url": N_URL,
        "encerrar": N_ENCERRAR,
    }.get(state.get("intencao", "conversar"), N_DETECTAR)


def _rotear_por_erro(state: AgentState) -> str:
    """Aresta condicional após ``detectar_erro``."""
    return N_CORRIGIR if state.get("tem_erro") else N_RAG


def construir_grafo(checkpointer: Any | None = None) -> Any:
    """Monta e compila o grafo. ``checkpointer`` é opcional (ex.: PostgresSaver)."""
    g: StateGraph[AgentState, Any, Any, Any] = StateGraph(AgentState)

    g.add_node(N_INTENCAO, classificar_intencao)
    g.add_node(N_AGENDAR, extrair_agendamento)
    g.add_node(N_TRADUZIR, transcrever_traduzir)
    g.add_node(N_URL, registrar_url)
    g.add_node(N_ENCERRAR, encerrar_sessao)
    g.add_node(N_DETECTAR, detectar_erro)
    g.add_node(N_CORRIGIR, gerar_correcao)
    g.add_node(N_RAG, recuperar_contexto)
    g.add_node(N_RESPONDER, gerar_resposta)
    g.add_node(N_SAIDA, formatar_saida)

    g.add_edge(START, N_INTENCAO)
    g.add_conditional_edges(
        N_INTENCAO,
        _rotear_por_intencao,
        [N_AGENDAR, N_TRADUZIR, N_URL, N_ENCERRAR, N_DETECTAR, N_RAG],
    )
    g.add_conditional_edges(N_DETECTAR, _rotear_por_erro, [N_CORRIGIR, N_RAG])
    g.add_edge(N_CORRIGIR, N_RAG)
    g.add_edge(N_RAG, N_RESPONDER)
    g.add_edge(N_RESPONDER, N_SAIDA)

    for terminal in (N_AGENDAR, N_TRADUZIR, N_URL, N_ENCERRAR):
        g.add_edge(terminal, N_SAIDA)

    g.add_edge(N_SAIDA, END)

    return g.compile(checkpointer=checkpointer)
