"""Nó ``gerar_resposta`` (RF01): a fala principal do tutor."""

from typing import Any, Literal

from langchain_core.runnables import RunnableConfig

from app.agents.services import servicos
from app.agents.state import AgentState
from app.llm.base import Mensagem

_MAX_TURNOS_HISTORICO = 12

_PROMPT_SISTEMA = (
    "Você é um tutor de {idioma_alvo} conversando pelo WhatsApp com um aluno cujo idioma "
    "materno é {idioma_materno}. Responda SEMPRE em {idioma_alvo}, de forma natural, curta "
    "(2 a 4 frases) e encorajadora, mantendo o assunto e fazendo uma pergunta para continuar "
    "a conversa. Não repita correções: elas já foram enviadas separadamente. "
    "Não use markdown.{bloco_contexto}{bloco_proativo}"
)

_BLOCO_CONTEXTO = (
    "\n\nMateriais que o aluno compartilhou (use para puxar assunto e vocabulário):\n{contexto}"
)
_BLOCO_PROATIVO = (
    "\n\nEsta é uma sessão agendada: você está iniciando a conversa. Cumprimente brevemente e "
    "proponha um tópico de prática relacionado aos materiais, se houver."
)


def _montar_mensagens(state: AgentState) -> list[Mensagem]:
    contexto = state.get("contexto_rag") or []
    bloco_contexto = (
        _BLOCO_CONTEXTO.format(contexto="\n---\n".join(contexto[:4])) if contexto else ""
    )
    bloco_proativo = _BLOCO_PROATIVO if state.get("modo") == "proativo" else ""
    sistema = _PROMPT_SISTEMA.format(
        idioma_alvo=state.get("idioma_alvo", "en"),
        idioma_materno=state.get("idioma_materno", "pt-BR"),
        bloco_contexto=bloco_contexto,
        bloco_proativo=bloco_proativo,
    )
    mensagens: list[Mensagem] = [Mensagem("system", sistema)]
    for turno in (state.get("historico") or [])[-_MAX_TURNOS_HISTORICO:]:
        papel: Literal["user", "assistant"] = "user" if turno.papel == "aluno" else "assistant"
        mensagens.append(Mensagem(papel, turno.texto))
    texto = state.get("mensagem_texto") or ""
    if texto:
        mensagens.append(Mensagem("user", texto))
    elif state.get("modo") == "proativo":
        mensagens.append(Mensagem("user", "(inicie a sessão)"))
    return mensagens


def _responder_em_audio(state: AgentState) -> bool:
    """Regra SPEC-RF01 §4: áudio se o aluno mandou áudio ou prefere áudio."""
    if state.get("modo") == "proativo":
        return bool(state.get("preferencia_audio"))
    return bool(state.get("mensagem_era_audio") or state.get("preferencia_audio"))


async def gerar_resposta(state: AgentState, config: RunnableConfig | None = None) -> dict[str, Any]:
    """Gera a resposta principal com o LLM de perfil forte."""
    llm = servicos(config).get("llm")
    if llm is None:
        return {"resposta_texto": None, "resposta_em_audio": False}
    resp = await llm.complete(_montar_mensagens(state), perfil="forte", temperatura=0.6)
    return {
        "resposta_texto": resp.texto.strip(),
        "resposta_em_audio": _responder_em_audio(state),
    }
