"""Estado do grafo de agentes e tipos auxiliares (ver docs/DAG.md §1)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, TypedDict

Intencao = Literal["conversar", "agendar", "nao_entendi", "enviar_url", "encerrar"]
Modo = Literal["reativo", "proativo"]
TipoResposta = Literal["texto", "audio", "correcao"]
CategoriaCorrecao = Literal["gramatica", "ortografia", "nao_nativo", "pronuncia"]
Recorrencia = Literal["diaria", "semanal"]


@dataclass(frozen=True)
class Turno:
    """Um turno anterior da conversa, já persistido."""

    papel: Literal["aluno", "agente"]
    texto: str
    era_audio: bool = False


@dataclass(frozen=True)
class Resposta:
    """Uma mensagem a ser enviada ao WhatsApp, na ordem em que aparece na lista."""

    tipo: TipoResposta
    texto: str  # para 'audio', é o texto que será sintetizado


@dataclass(frozen=True)
class Agendamento:
    """Resultado da extração de um pedido de agendamento (RF04)."""

    data_hora: datetime | None
    recorrencia: Recorrencia | None
    topico: str | None
    ambiguo: bool


@dataclass(frozen=True)
class Correcao:
    """Resultado da detecção de erro (RF02)."""

    trecho_original: str
    trecho_corrigido: str
    explicacao: str
    categoria: CategoriaCorrecao


class AgentState(TypedDict, total=False):
    """Estado compartilhado entre os nós do grafo.

    Campos de entrada são preenchidos por quem invoca o grafo (webhook ou
    scheduler). Os demais são produzidos pelos nós.
    """

    # --- entrada -------------------------------------------------------
    usuario_id: str
    sessao_id: str
    idioma_alvo: str
    idioma_materno: str
    modo: Modo
    mensagem_texto: str
    mensagem_era_audio: bool
    historico: list[Turno]
    ultimo_audio_agente: str | None
    preferencia_audio: bool

    # --- produzido pelos nós --------------------------------------------
    intencao: Intencao
    agendamento: Agendamento | None
    url_enviada: str | None
    contexto_rag: list[str]
    tem_erro: bool
    correcao: Correcao | None
    correcao_texto: str | None
    resposta_texto: str | None
    resposta_em_audio: bool

    # --- saída ----------------------------------------------------------
    respostas: list[Resposta]


def estado_inicial(
    *,
    usuario_id: str,
    sessao_id: str,
    idioma_alvo: str,
    idioma_materno: str,
    mensagem_texto: str = "",
    mensagem_era_audio: bool = False,
    modo: Modo = "reativo",
    historico: list[Turno] | None = None,
    ultimo_audio_agente: str | None = None,
    preferencia_audio: bool = False,
) -> AgentState:
    """Constrói um estado de entrada válido com defaults seguros."""
    return AgentState(
        usuario_id=usuario_id,
        sessao_id=sessao_id,
        idioma_alvo=idioma_alvo,
        idioma_materno=idioma_materno,
        modo=modo,
        mensagem_texto=mensagem_texto,
        mensagem_era_audio=mensagem_era_audio,
        historico=historico or [],
        ultimo_audio_agente=ultimo_audio_agente,
        preferencia_audio=preferencia_audio,
        agendamento=None,
        url_enviada=None,
        contexto_rag=[],
        tem_erro=False,
        correcao=None,
        correcao_texto=None,
        resposta_texto=None,
        resposta_em_audio=False,
        respostas=[],
    )
