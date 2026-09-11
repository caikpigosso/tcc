"""Nó ``extrair_agendamento`` (RF04)."""

import json
from datetime import datetime, timezone
from typing import Any, cast

from langchain_core.runnables import RunnableConfig

from app.agents.services import servicos
from app.agents.state import Agendamento, AgentState, Recorrencia
from app.llm.base import Mensagem

_PROMPT_SISTEMA = (
    "Extraia um agendamento de estudo da mensagem do aluno. Agora é {agora} (ISO 8601, com "
    'fuso). Responda SOMENTE um JSON: {{"data_hora": <ISO 8601 com fuso ou null>, '
    '"recorrencia": <"diaria"|"semanal"|null>, "topico": <str|null>, '
    '"ambiguo": <bool>}}. Resolva prazos relativos somando a duração completa ao instante '
    "'agora', preservando o fuso e os segundos: 'daqui uns 10 min', 'em 10 minutos' e "
    "'in 10 minutes' significam agora + 10 minutos, com ambiguo=false. Não é necessário "
    "informar dia e hora explícitos nesses pedidos. 'Uns' ou 'cerca de' não impedem o "
    "agendamento: use a quantidade indicada. Em durações compostas, some todas as unidades. "
    "Marque ambiguo=true somente se não for possível deduzir um instante, como em "
    "'mais tarde' ou 'qualquer dia', sem duração nem horário definidos."
)

_RECORRENCIAS = {"diaria", "semanal"}


def _parse_iso(valor: object) -> datetime | None:
    if not isinstance(valor, str) or not valor:
        return None
    try:
        dt = datetime.fromisoformat(valor.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


async def extrair_agendamento(
    state: AgentState, config: RunnableConfig | None = None
) -> dict[str, Any]:
    """Extrai data/hora/recorrência/tópico via LLM de perfil rápido."""
    svc = servicos(config)
    llm = svc.get("llm")
    agora_fn = svc.get("agora") or (lambda: datetime.now(timezone.utc))
    agora = agora_fn()

    if llm is None:
        ag = Agendamento(None, None, None, True)
        return {"agendamento": ag, "resposta_texto": _msg_ambiguo()}

    resp = await llm.complete(
        [
            Mensagem("system", _PROMPT_SISTEMA.format(agora=agora.isoformat())),
            Mensagem("user", state.get("mensagem_texto") or ""),
        ],
        perfil="rapido",
        json_mode=True,
        temperatura=0.0,
        max_tokens=150,
    )
    try:
        dado = json.loads(resp.texto)
    except json.JSONDecodeError:
        dado = {}

    data_hora = _parse_iso(dado.get("data_hora"))
    rec = dado.get("recorrencia")
    recorrencia = cast(Recorrencia, rec) if rec in _RECORRENCIAS else None
    topico = str(dado["topico"]) if dado.get("topico") else None
    ambiguo = bool(dado.get("ambiguo")) or data_hora is None

    ag = Agendamento(data_hora=data_hora, recorrencia=recorrencia, topico=topico, ambiguo=ambiguo)
    return {"agendamento": ag, "resposta_texto": _msg_ambiguo() if ambiguo else _msg_ok(ag)}


def _msg_ambiguo() -> str:
    return "Claro! Me diz o dia e o horário exatos (ex.: amanhã às 19h) que eu te chamo."


def _msg_ok(ag: Agendamento) -> str:
    assert ag.data_hora is not None
    quando = ag.data_hora.strftime("%d/%m às %H:%M")
    topico = f" para falarmos de {ag.topico}" if ag.topico else ""
    rec = {"diaria": " todos os dias", "semanal": " toda semana"}.get(ag.recorrencia or "", "")
    return f"Combinado! Te chamo em {quando}{rec}{topico}."
