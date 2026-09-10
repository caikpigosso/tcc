"""Nó ``encerrar_sessao``."""

from typing import Any

from langchain_core.runnables import RunnableConfig

from app.agents.state import AgentState

_DESPEDIDAS = {
    "en": "Great session! See you next time. 👋",
    "es": "¡Buena sesión! Hasta la próxima. 👋",
    "fr": "Bonne session ! À la prochaine. 👋",
}


async def encerrar_sessao(
    state: AgentState, config: RunnableConfig | None = None
) -> dict[str, Any]:
    """Despede-se no idioma alvo. A mudança de status da sessão é feita fora do grafo."""
    idioma = state.get("idioma_alvo", "en")
    return {"resposta_texto": _DESPEDIDAS.get(idioma, _DESPEDIDAS["en"])}
