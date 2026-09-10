"""Nó ``formatar_saida``: monta a lista ordenada de respostas (SPEC-RF01 §5, SPEC-RF02 §4)."""

from typing import Any

from langchain_core.runnables import RunnableConfig

from app.agents.state import AgentState, Resposta, TipoResposta


async def formatar_saida(state: AgentState, config: RunnableConfig | None = None) -> dict[str, Any]:
    """Ordem: correção (texto) → resposta principal (áudio ou texto)."""
    respostas: list[Resposta] = []

    correcao = state.get("correcao_texto")
    if correcao:
        respostas.append(Resposta(tipo="correcao", texto=correcao))

    principal = (state.get("resposta_texto") or "").strip()
    if principal:
        tipo: TipoResposta = "audio" if state.get("resposta_em_audio") else "texto"
        respostas.append(Resposta(tipo=tipo, texto=principal))

    if not respostas:
        respostas.append(
            Resposta(tipo="texto", texto="Desculpe, não consegui responder agora. Pode repetir?")
        )

    return {"respostas": respostas}
