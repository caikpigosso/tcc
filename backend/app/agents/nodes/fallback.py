"""Nó ``transcrever_traduzir`` (RF03)."""

from typing import Any

from langchain_core.runnables import RunnableConfig

from app.agents.services import servicos
from app.agents.state import AgentState
from app.llm.base import Mensagem

_SINAIS_CONFIRMACAO = ("sim", "yes", "traduz", "tradu", "please", "por favor", "quero", "pode")
_SINAIS_PEDIDO_DIRETO = ("traduz", "tradu", "translate", "em português", "em portugues")


def _pediu_traducao_direto(texto: str) -> bool:
    t = texto.lower()
    return any(s in t for s in _SINAIS_PEDIDO_DIRETO)


def _confirmou_traducao(state: AgentState) -> bool:
    """True se o último turno do agente foi a oferta de tradução e o aluno confirmou."""
    historico = state.get("historico") or []
    if not historico or historico[-1].papel != "agente":
        return False
    if (
        "tradução" not in historico[-1].texto.lower()
        and "traducao" not in historico[-1].texto.lower()
    ):
        return False
    t = (state.get("mensagem_texto") or "").lower().strip()
    return any(t == s or t.startswith(s) for s in _SINAIS_CONFIRMACAO)


async def transcrever_traduzir(
    state: AgentState, config: RunnableConfig | None = None
) -> dict[str, Any]:
    """Envia transcrição do último áudio e/ou sua tradução para o idioma materno."""
    transcricao = state.get("ultimo_audio_agente") or ""
    if not transcricao:
        return {
            "resposta_texto": "Ainda não te mandei nenhum áudio nesta conversa. Vamos continuar?"
        }

    texto_aluno = state.get("mensagem_texto") or ""
    quer_traducao = _pediu_traducao_direto(texto_aluno) or _confirmou_traducao(state)

    if not quer_traducao:
        return {
            "resposta_texto": (
                f'Aqui está o que eu disse:\n\n"{transcricao}"\n\nQuer que eu mande a tradução?'
            )
        }

    llm = servicos(config).get("llm")
    if llm is None:
        return {"resposta_texto": f'"{transcricao}"\n\n(tradução indisponível no momento)'}

    resp = await llm.complete(
        [
            Mensagem(
                "system",
                f"Traduza o texto do usuário para {state.get('idioma_materno', 'pt-BR')}. "
                "Responda só a tradução, sem comentários.",
            ),
            Mensagem("user", transcricao),
        ],
        perfil="forte",
        temperatura=0.0,
        max_tokens=400,
    )
    traducao = resp.texto.strip()
    if _confirmou_traducao(state):
        return {"resposta_texto": f'Tradução:\n"{traducao}"'}
    return {"resposta_texto": f'"{transcricao}"\n\nTradução:\n"{traducao}"'}
