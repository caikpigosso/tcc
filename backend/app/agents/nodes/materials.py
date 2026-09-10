"""Nó ``registrar_url`` (RF05)."""

from langchain_core.runnables import RunnableConfig

from app.agents.services import servicos
from app.agents.state import AgentState


async def registrar_url(state: AgentState, config: RunnableConfig | None = None) -> dict:
    """Enfileira a URL para processamento e confirma ao aluno."""
    url = state.get("url_enviada")
    if not url:
        return {"resposta_texto": "Não encontrei um link na sua mensagem. Pode reenviar?"}
    rag = servicos(config).get("rag")
    if rag is not None:
        await rag.registrar_url(state["usuario_id"], url)
    return {"resposta_texto": "Recebi o link! Vou ler e já uso na nossa próxima conversa."}
