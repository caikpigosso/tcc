"""Nó ``transcrever_traduzir`` (RF03)."""

import re

from langchain_core.runnables import RunnableConfig

from app.agents.help_request import pedido_ajuda_atual
from app.agents.nodes.fallback_segments import OFERTAS_TRADUCAO, preparar_transcricao
from app.agents.segments import configuracao_ativa
from app.agents.services import servicos
from app.agents.state import AgentState
from app.llm.base import Mensagem

_CONFIRMACAO_RE = re.compile(
    r"(?:sim|yes|sí|si|oui|please|por favor|quero|pode)"
    r"(?:[,\s]+(?:por favor|please|pode traduzir|quero a tradução))?[.!?\s]*",
    re.IGNORECASE,
)
_OFERTA_TRADUCAO = "Quer que eu mande a tradução?"
_RECUSA_RE = re.compile(
    r"(?:não|nao)(?:\s+(?:precisa|quero|traduza|traduzir|obrigad[oa])\b|[,!.?]|$)"
    r"|no(?:\s+thanks\b|[,!.?]|$)|non(?:\s+merci\b|[,!.?]|$)"
    r"|(?:don't|do not)\s+translate\b",
    re.IGNORECASE,
)


def confirmou_traducao(state: AgentState) -> bool:
    """True se o último turno do agente foi a oferta de tradução e o aluno confirmou."""
    historico = state.get("historico") or []
    if not historico or historico[-1].papel != "agente":
        return False
    if not historico[-1].texto.rstrip().endswith(tuple(OFERTAS_TRADUCAO.values())):
        return False
    t = (state.get("mensagem_texto") or "").lower().strip()
    return bool(_CONFIRMACAO_RE.fullmatch(t))


def recusou_traducao(state: AgentState) -> bool:
    historico = state.get("historico") or []
    return bool(
        historico
        and historico[-1].papel == "agente"
        and historico[-1].texto.rstrip().endswith(tuple(OFERTAS_TRADUCAO.values()))
        and _RECUSA_RE.match((state.get("mensagem_texto") or "").strip())
    )


async def transcrever_traduzir(
    state: AgentState, config: RunnableConfig | None = None
) -> AgentState:
    """Envia transcrição do último áudio e/ou sua tradução para o idioma materno."""
    if configuracao_ativa(state) is not None:
        confirmou = confirmou_traducao(state)
        return await preparar_transcricao(
            state,
            servicos(config).get("llm"),
            traduzir=pedido_ajuda_atual(state.get("mensagem_texto") or "") == "traducao"
            or confirmou,
            confirmou=confirmou,
        )
    transcricao = state.get("ultimo_audio_agente") or ""
    if not transcricao:
        return {
            "resposta_texto": "Ainda não te mandei nenhum áudio nesta conversa. Vamos continuar?"
        }

    texto_aluno = state.get("mensagem_texto") or ""
    quer_traducao = pedido_ajuda_atual(texto_aluno) == "traducao" or confirmou_traducao(state)

    if not quer_traducao:
        return {
            "resposta_texto": (
                f'Aqui está o que eu disse:\n\n"{transcricao}"\n\n{_OFERTA_TRADUCAO}'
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
    if confirmou_traducao(state):
        return {"resposta_texto": f'Tradução:\n"{traducao}"'}
    return {"resposta_texto": f'"{transcricao}"\n\nTradução:\n"{traducao}"'}
