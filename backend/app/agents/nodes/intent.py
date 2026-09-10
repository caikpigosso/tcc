"""Nó ``classificar_intencao`` (RF01, RF03, RF04, RF05).

Estratégia em duas camadas:
1. Heurísticas determinísticas e baratas (URL, sinais de "não entendi", encerramento).
2. LLM de perfil ``rapido`` só quando a heurística não decide.
"""

import json
import re
from typing import Any, cast

from langchain_core.runnables import RunnableConfig

from app.agents.services import servicos
from app.agents.state import AgentState, Intencao
from app.llm.base import Mensagem

_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)

_SINAIS_NAO_ENTENDI = (
    "não entendi",
    "nao entendi",
    "não escutei",
    "nao escutei",
    "repete",
    "repetir",
    "pode escrever",
    "manda em texto",
    "escreve",
    "what?",
    "didn't understand",
    "didnt understand",
    "i don't understand",
    "translate",
    "traduz",
    "tradução",
    "traducao",
    "no entendí",
    "no entendi",
    "¿qué?",
)
_SINAIS_ENCERRAR = (
    "tchau",
    "até mais",
    "ate mais",
    "bye",
    "encerrar",
    "parar por hoje",
    "chega por hoje",
    "adiós",
    "adios",
    "hasta luego",
    "goodbye",
    "see you",
)
# Horário explícito: "19h", "19 h", "19hs", "19:30", "7pm"
_HORA_RE = re.compile(r"\b\d{1,2}\s?(?:h|hs|:\d{2}|pm|am)\b", re.IGNORECASE)
_SINAIS_AGENDAR = (
    "amanhã",
    "amanha",
    "hoje às",
    "hoje as",
    "horas",
    "agenda",
    "agendar",
    "me lembra",
    "lembrete",
    "mais tarde",
    "sexta",
    "segunda",
    "terça",
    "terca",
    "quarta",
    "quinta",
    "sábado",
    "sabado",
    "domingo",
    "todo dia",
    "toda semana",
    "tomorrow",
    "schedule",
    "remind me",
    "later today",
    "next week",
    "every day",
)


def _tem_sinal_agendamento(texto_lower: str) -> bool:
    return bool(_HORA_RE.search(texto_lower)) or any(s in texto_lower for s in _SINAIS_AGENDAR)


_PROMPT_SISTEMA = (
    "Você classifica a intenção da mensagem de um aluno de idiomas conversando com um tutor. "
    'Responda SOMENTE um JSON: {"intencao": <uma de: conversar, agendar, nao_entendi, '
    "enviar_url, encerrar>}. Use 'agendar' apenas se o aluno pede para estudar/ser chamado em "
    "um momento futuro. Use 'nao_entendi' apenas se o aluno diz que não compreendeu um áudio "
    "ou pede transcrição/tradução. Na dúvida, 'conversar'."
)

_VALIDAS: frozenset[str] = frozenset(
    {"conversar", "agendar", "nao_entendi", "enviar_url", "encerrar"}
)


def _heuristica(texto: str, tem_audio_anterior: bool) -> tuple[Intencao | None, str | None]:
    """Retorna (intencao, url) quando consegue decidir sem LLM; senão (None, url)."""
    t = texto.strip().lower()
    url_match = _URL_RE.search(texto)
    url = url_match.group(0) if url_match else None

    if url:
        resto = _URL_RE.sub("", texto).strip()
        # Só URL (ou quase nada além dela) → registrar material
        if len(resto.split()) <= 3:
            return "enviar_url", url

    if not t:
        return "conversar", url

    if tem_audio_anterior and any(s in t for s in _SINAIS_NAO_ENTENDI):
        return "nao_entendi", url

    if any(t == s or t.startswith(s) for s in _SINAIS_ENCERRAR):
        return "encerrar", url

    return None, url


async def classificar_intencao(
    state: AgentState, config: RunnableConfig | None = None
) -> dict[str, Any]:
    """Decide para qual ramo do grafo a mensagem vai (ver docs/DAG.md §4)."""
    texto = state.get("mensagem_texto", "") or ""
    tem_audio_anterior = bool(state.get("ultimo_audio_agente"))

    # Modo proativo: não há mensagem do aluno; segue direto para conversar.
    if state.get("modo") == "proativo":
        return {"intencao": "conversar", "url_enviada": None}

    intencao, url = _heuristica(texto, tem_audio_anterior)
    if intencao is not None:
        return {"intencao": intencao, "url_enviada": url}

    # Só consulta o LLM se houver sinal de agendamento — mensagens comuns não pagam a chamada.
    if not _tem_sinal_agendamento(texto.lower()):
        return {"intencao": "conversar", "url_enviada": url}

    llm = servicos(config).get("llm")
    if llm is None:
        return {"intencao": "conversar", "url_enviada": url}

    resp = await llm.complete(
        [Mensagem("system", _PROMPT_SISTEMA), Mensagem("user", texto)],
        perfil="rapido",
        json_mode=True,
        temperatura=0.0,
        max_tokens=40,
    )
    try:
        dado = json.loads(resp.texto)
        valor = str(dado.get("intencao", "conversar"))
    except (json.JSONDecodeError, AttributeError):
        valor = "conversar"
    if valor not in _VALIDAS:
        valor = "conversar"
    if valor == "nao_entendi" and not tem_audio_anterior:
        valor = "conversar"
    return {"intencao": cast(Intencao, valor), "url_enviada": url}
