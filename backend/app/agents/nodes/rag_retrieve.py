"""Nó ``recuperar_contexto`` (RF05): busca trechos relevantes dos materiais do aluno."""

from typing import Any

from langchain_core.runnables import RunnableConfig

from app.agents.services import servicos
from app.agents.state import AgentState

_K = 4


async def recuperar_contexto(
    state: AgentState, config: RunnableConfig | None = None
) -> dict[str, Any]:
    """Consulta o serviço de RAG; sem serviço ou sem consulta, contexto vazio."""
    rag = servicos(config).get("rag")
    consulta = (state.get("mensagem_texto") or "").strip()
    if rag is None:
        return {"contexto_rag": []}
    if not consulta:
        # Modo proativo: usa o histórico recente como consulta, se houver.
        historico = state.get("historico") or []
        consulta = " ".join(t.texto for t in historico[-3:]).strip()
    if not consulta:
        return {"contexto_rag": []}
    trechos = await rag.buscar(state["usuario_id"], consulta, k=_K)
    return {"contexto_rag": list(trechos)}
