"""Execução de um turno completo de conversa (RF01, RF02, RF04).

Ponte entre as bordas (webhook do WhatsApp, scheduler) e o grafo LangGraph.
É o **único** arquivo de ``app/agents/`` que fala com o banco: os nós continuam
puros e recebem tudo por injeção via ``config["configurable"]``.

Responsabilidades de :func:`processar_turno`, na ordem:

1. descartar reenvios da Meta pelo ``whatsapp_message_id`` (idempotência);
2. resolver a sessão de estudo ativa (ou abrir uma nova após a janela de inatividade);
3. montar histórico e ``ultimo_audio_agente`` a partir das mensagens da sessão;
4. persistir a mensagem recebida;
5. montar o ``LLMRouter`` com os tokens do aluno descriptografados;
6. invocar o grafo;
7. persistir o agendamento extraído (RF04) e as respostas do agente;
8. devolver as respostas para quem for enviá-las.

O envio ao WhatsApp **não** acontece aqui: este módulo devolve a lista de
``Resposta`` e quem chamou (webhook ou scheduler) entrega ao aluno. Assim o
turno inteiro é testável sem rede.
"""

from __future__ import annotations

import importlib
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, cast

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.graph import construir_grafo
from app.agents.services import RAGService, TarefasEmSegundoPlano
from app.agents.state import Agendamento, Modo, Resposta, Turno, estado_inicial
from app.config import Settings, get_settings
from app.crypto import CryptoError, TokenCipher
from app.db import (
    ConfiguracaoAPI,
    Mensagem,
    Remetente,
    SessaoEstudo,
    StatusSessao,
    TipoConteudo,
    Usuario,
)
from app.llm.base import EmbeddingProvider, LLMProvider
from app.llm.router import LLMRouter, SemProvedorDisponivel
from app.observabilidade import medir_turno

log = logging.getLogger(__name__)

# Depois deste tempo sem nenhuma mensagem, a conversa seguinte abre uma sessão nova.
JANELA_SESSAO = timedelta(minutes=30)

# Quantos turnos anteriores entram no estado do grafo (o prompt do tutor corta em 12).
MAX_TURNOS_HISTORICO = 20

PROVEDORES_LLM: tuple[str, ...] = ("openai", "anthropic", "deepseek")
PROVEDORES_VOZ: tuple[str, ...] = ("elevenlabs", "fishaudio")

MSG_SEM_TOKEN = (
    "Ainda não encontrei uma chave de API no seu cadastro, então não consigo responder agora. "
    "Entre no painel do AILang, abra a aba Tokens e cadastre a chave de um provedor "
    "(OpenAI, Anthropic ou DeepSeek). Assim que salvar, é só me chamar aqui."
)

_TIPO_MENSAGEM: dict[str, TipoConteudo] = {
    "texto": TipoConteudo.TEXTO,
    "audio": TipoConteudo.AUDIO,
    "correcao": TipoConteudo.CORRECAO,
}


def agora_utc() -> datetime:
    """Relógio padrão do runner (injetável para testes determinísticos)."""
    return datetime.now(timezone.utc)


def com_fuso(dt: datetime) -> datetime:
    """Normaliza para UTC. Bancos sem suporte a fuso (SQLite) devolvem datas ingênuas."""
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


# --------------------------------------------------------------------------- chaves
@dataclass(frozen=True)
class ChavesAluno:
    """Tokens do aluno em claro.

    Existem apenas em memória, durante o turno. Nunca devem ser logados,
    serializados nem persistidos (RNF01).
    """

    llm: dict[str, str] = field(default_factory=dict)
    voz: dict[str, str] = field(default_factory=dict)

    def chave_de(self, provedor: str | None) -> str:
        """Chave de voz de um provedor específico (vazia se não houver)."""
        return self.voz.get(provedor or "", "")


async def carregar_chaves(
    session: AsyncSession, usuario: Usuario, *, settings: Settings | None = None
) -> ChavesAluno:
    """Lê e descriptografa os tokens do aluno (RF06/RNF01).

    Tokens corrompidos ou cifrados com outra chave mestra são ignorados com
    aviso — nunca se registra o conteúdo, só o nome do provedor.
    """
    settings = settings or get_settings()
    cfg = await session.scalar(
        select(ConfiguracaoAPI).where(ConfiguracaoAPI.usuario_id == usuario.id)
    )
    if cfg is None:
        return ChavesAluno()

    cipher = TokenCipher(settings.master_key)
    llm: dict[str, str] = {}
    voz: dict[str, str] = {}
    for provedor in (*PROVEDORES_LLM, *PROVEDORES_VOZ):
        cifrado = getattr(cfg, f"token_{provedor}_criptografado", None)
        if not cifrado:
            continue
        try:
            valor = cipher.decrypt(str(cifrado), usuario.id)
        except CryptoError:
            log.warning("Token do provedor %s não pôde ser descriptografado.", provedor)
            continue
        destino = llm if provedor in PROVEDORES_LLM else voz
        destino[provedor] = valor
    return ChavesAluno(llm=llm, voz=voz)


# ----------------------------------------------------------------------- provedores
def _classe_provedor(nome: str) -> type[Any] | None:
    """Procura o adaptador concreto de ``nome`` em ``app.llm.providers``.

    Tolerante de propósito: enquanto um adaptador não existir, o provedor
    simplesmente fica de fora do roteador.
    """
    for caminho in ("app.llm.providers", f"app.llm.providers.{nome}_provider"):
        try:
            modulo = importlib.import_module(caminho)
        except ImportError:
            continue
        for obj in vars(modulo).values():
            if isinstance(obj, type) and getattr(obj, "nome", None) == nome:
                return obj
    return None


def provedores_disponiveis() -> dict[str, LLMProvider]:
    """Instancia os adaptadores de LLM publicados em ``app.llm.providers``."""
    encontrados: dict[str, LLMProvider] = {}
    for nome in PROVEDORES_LLM:
        classe = _classe_provedor(nome)
        if classe is None:
            continue
        try:
            encontrados[nome] = cast(LLMProvider, classe())
        except Exception as exc:  # adaptador incompleto não derruba o turno
            log.warning("Adaptador de %s indisponível: %s", nome, type(exc).__name__)
    return encontrados


def _embedding_de(
    provedores: Mapping[str, LLMProvider], settings: Settings
) -> EmbeddingProvider | None:
    """O adaptador de embeddings é o mesmo do provedor configurado, se ele implementar."""
    prov = provedores.get(settings.embedding_provider)
    if prov is not None and hasattr(prov, "embed"):
        return cast(EmbeddingProvider, prov)
    return None


# ------------------------------------------------------------------------- serviços
_grafo_padrao: Any | None = None


def grafo_padrao() -> Any:
    """Grafo compilado, criado uma única vez por processo."""
    global _grafo_padrao
    if _grafo_padrao is None:
        _grafo_padrao = construir_grafo()
    return _grafo_padrao


@dataclass
class ServicosTurno:
    """Colaboradores externos de um turno — todos substituíveis por dublês.

    ``grafo`` e ``provedores`` em ``None`` significam "descobrir o padrão".
    """

    grafo: Any | None = None
    provedores: Mapping[str, LLMProvider] | None = None
    embedding: EmbeddingProvider | None = None
    rag: RAGService | None = None
    #: Executor do trabalho que não pode segurar a resposta ao aluno (ex.: indexar
    #: uma URL). Em ``None``, os nós caem no executor padrão do processo.
    tarefas: TarefasEmSegundoPlano | None = None
    settings: Settings | None = None
    agora: Callable[[], datetime] = agora_utc


# --------------------------------------------------------------------------- sessão
async def _ultima_atividade(session: AsyncSession, sessao: SessaoEstudo) -> datetime:
    """Instante da última mensagem da sessão; sem mensagens, a data de agendamento."""
    ultima = await session.scalar(
        select(func.max(Mensagem.enviada_em)).where(Mensagem.sessao_id == sessao.id)
    )
    return com_fuso(ultima if ultima is not None else sessao.data_agendada)


async def resolver_sessao(
    session: AsyncSession,
    usuario: Usuario,
    *,
    agora: datetime,
    janela: timedelta = JANELA_SESSAO,
) -> SessaoEstudo:
    """Reaproveita a sessão em andamento do aluno ou abre uma nova.

    A sessão em andamento é reaproveitada enquanto houver atividade dentro de
    ``janela`` (padrão: 30 min). Passado esse tempo ela é encerrada e a conversa
    seguinte começa em uma sessão nova — assim o histórico enviado ao LLM não
    mistura assuntos de dias diferentes.
    """
    atual = await session.scalar(
        select(SessaoEstudo)
        .where(
            SessaoEstudo.usuario_id == usuario.id,
            SessaoEstudo.status == StatusSessao.EM_ANDAMENTO,
        )
        .order_by(SessaoEstudo.data_agendada.desc())
        .limit(1)
    )
    if atual is not None:
        if agora - await _ultima_atividade(session, atual) <= janela:
            return atual
        atual.status = StatusSessao.CONCLUIDA
        log.info("Sessão %s encerrada por inatividade.", atual.id)

    nova = SessaoEstudo(
        usuario_id=usuario.id,
        data_agendada=agora,
        status=StatusSessao.EM_ANDAMENTO,
    )
    session.add(nova)
    await session.flush()
    return nova


async def _carregar_historico(session: AsyncSession, sessao_id: str) -> list[Turno]:
    """Últimos turnos da sessão, do mais antigo para o mais novo.

    Correções (RF02) ficam de fora: elas já foram entregues ao aluno e o prompt
    do tutor pede explicitamente para não repeti-las.
    """
    stmt = (
        select(Mensagem)
        .where(
            Mensagem.sessao_id == sessao_id,
            Mensagem.tipo_conteudo != TipoConteudo.CORRECAO,
        )
        .order_by(Mensagem.enviada_em.desc(), Mensagem.id.desc())
        .limit(MAX_TURNOS_HISTORICO)
    )
    mensagens = list((await session.scalars(stmt)).all())
    mensagens.reverse()
    return [
        Turno(
            papel="aluno" if m.remetente is Remetente.ALUNO else "agente",
            texto=m.conteudo_texto or "",
            era_audio=m.tipo_conteudo is TipoConteudo.AUDIO,
        )
        for m in mensagens
    ]


async def _ultimo_audio_agente(session: AsyncSession, sessao_id: str) -> str | None:
    """Texto do último áudio enviado pelo tutor — insumo do nó de RF03."""
    return await session.scalar(
        select(Mensagem.conteudo_texto)
        .where(
            Mensagem.sessao_id == sessao_id,
            Mensagem.remetente == Remetente.AGENTE,
            Mensagem.tipo_conteudo == TipoConteudo.AUDIO,
        )
        .order_by(Mensagem.enviada_em.desc(), Mensagem.id.desc())
        .limit(1)
    )


async def _ja_processada(session: AsyncSession, whatsapp_message_id: str) -> bool:
    """A Meta reenvia o mesmo evento em timeout; o id da mensagem é a trava."""
    existente = await session.scalar(
        select(Mensagem.id).where(Mensagem.whatsapp_message_id == whatsapp_message_id)
    )
    return existente is not None


def _persistir_agendamento(
    session: AsyncSession, usuario: Usuario, agendamento: Agendamento | None
) -> SessaoEstudo | None:
    """Grava a sessão pendente prometida ao aluno (RF04 §4).

    Pedido ambíguo ("mais tarde") não vira sessão: o grafo já respondeu pedindo
    o horário exato.
    """
    if agendamento is None or agendamento.ambiguo or agendamento.data_hora is None:
        return None
    nova = SessaoEstudo(
        usuario_id=usuario.id,
        data_agendada=com_fuso(agendamento.data_hora),
        status=StatusSessao.PENDENTE,
        topico_contexto=agendamento.topico,
        recorrencia=agendamento.recorrencia,
    )
    session.add(nova)
    log.info("Sessão pendente criada para o usuário %s.", usuario.id)
    return nova


# ---------------------------------------------------------------------------- turno
async def processar_turno(
    session: AsyncSession,
    usuario: Usuario,
    *,
    texto: str,
    era_audio: bool = False,
    whatsapp_message_id: str | None = None,
    url_audio: str | None = None,
    modo: Modo = "reativo",
    sessao_estudo: SessaoEstudo | None = None,
    servicos: ServicosTurno | None = None,
) -> list[Resposta]:
    """Executa um turno de ponta a ponta e devolve o que enviar ao aluno.

    ``sessao_estudo`` fixa a sessão (usado pelo scheduler, que já tem a sessão
    agendada em mãos). ``servicos`` injeta grafo, provedores e RAG; sem ele o
    runner descobre os padrões do processo.

    Reenvios da Meta (mesmo ``whatsapp_message_id``) devolvem lista vazia sem
    tocar no banco nem no grafo.
    """
    svc = servicos or ServicosTurno()
    settings = svc.settings or get_settings()
    agora = com_fuso(svc.agora())

    if whatsapp_message_id and await _ja_processada(session, whatsapp_message_id):
        log.info("Evento %s já processado; reenvio ignorado.", whatsapp_message_id)
        return []

    sessao = sessao_estudo or await resolver_sessao(session, usuario, agora=agora)

    # O histórico é lido antes de gravar a mensagem nova: ela entra no estado
    # como `mensagem_texto`, não como turno anterior.
    historico = await _carregar_historico(session, sessao.id)
    ultimo_audio = await _ultimo_audio_agente(session, sessao.id)

    if modo == "reativo":
        session.add(
            Mensagem(
                sessao_id=sessao.id,
                remetente=Remetente.ALUNO,
                tipo_conteudo=TipoConteudo.AUDIO if era_audio else TipoConteudo.TEXTO,
                conteudo_texto=texto,
                url_audio=url_audio,
                whatsapp_message_id=whatsapp_message_id,
                enviada_em=agora,
            )
        )
        await session.flush()

    chaves = await carregar_chaves(session, usuario, settings=settings)
    roteador = LLMRouter(
        svc.provedores if svc.provedores is not None else provedores_disponiveis(),
        chaves.llm,
        preferencia_rapido=settings.llm_preferencia_rapido,
        preferencia_forte=settings.llm_preferencia_forte,
        embedding=svc.embedding,
    )

    # O turno inteiro sai como um evento só no log: duração, provedor que
    # respondeu, se houve fallback, tokens e o formato da resposta. Nada do
    # conteúdo da conversa entra aí.
    with medir_turno(usuario_id=usuario.id, sessao_id=sessao.id, modo=modo) as metricas:
        respostas, agendamento, encerrou = await _executar_grafo(
            roteador,
            svc,
            estado_inicial(
                usuario_id=usuario.id,
                sessao_id=sessao.id,
                idioma_alvo=usuario.idioma_alvo,
                idioma_materno=usuario.idioma_materno,
                mensagem_texto=texto,
                mensagem_era_audio=era_audio,
                modo=modo,
                historico=historico,
                ultimo_audio_agente=ultimo_audio,
                # Preferência salva pelo aluno no painel: o nó `gerar_resposta` a
                # combina com `mensagem_era_audio` (SPEC-RF01 §4) e é ela, sozinha,
                # que decide o formato da sessão proativa (RF04 §7).
                preferencia_audio=usuario.preferencia_audio,
            ),
        )
        metricas.registrar_saida(
            respostas=len(respostas),
            houve_correcao=any(r.tipo == "correcao" for r in respostas),
            em_audio=any(r.tipo == "audio" for r in respostas),
        )

    _persistir_agendamento(session, usuario, agendamento)

    for ordem, resposta in enumerate(respostas, start=1):
        session.add(
            Mensagem(
                sessao_id=sessao.id,
                remetente=Remetente.AGENTE,
                tipo_conteudo=_TIPO_MENSAGEM.get(resposta.tipo, TipoConteudo.TEXTO),
                conteudo_texto=resposta.texto,
                # Milissegundos crescentes garantem a ordem do histórico mesmo
                # quando o banco não guarda precisão suficiente.
                enviada_em=agora + timedelta(milliseconds=ordem),
            )
        )

    if encerrou:
        sessao.status = StatusSessao.CONCLUIDA

    await session.commit()
    return respostas


async def _executar_grafo(
    roteador: LLMRouter, svc: ServicosTurno, estado: Any
) -> tuple[list[Resposta], Agendamento | None, bool]:
    """Invoca o grafo e extrai (respostas, agendamento, encerrou).

    Aluno sem nenhum token cadastrado recebe orientação em vez de um erro.
    """
    if not roteador.candidatos("forte") and not roteador.candidatos("rapido"):
        log.info("Aluno sem provedor de LLM cadastrado; respondendo com orientação.")
        return [Resposta(tipo="texto", texto=MSG_SEM_TOKEN)], None, False

    configuravel: dict[str, Any] = {"llm": roteador, "agora": svc.agora}
    if svc.rag is not None:
        configuravel["rag"] = svc.rag
    if svc.tarefas is not None:
        configuravel["tarefas"] = svc.tarefas

    grafo = svc.grafo if svc.grafo is not None else grafo_padrao()
    try:
        saida = await grafo.ainvoke(estado, config={"configurable": configuravel})
    except SemProvedorDisponivel:
        log.info("Nenhum provedor atendeu ao perfil pedido; respondendo com orientação.")
        return [Resposta(tipo="texto", texto=MSG_SEM_TOKEN)], None, False

    respostas = cast(list[Resposta], list(saida.get("respostas") or []))
    agendamento = cast("Agendamento | None", saida.get("agendamento"))
    return respostas, agendamento, saida.get("intencao") == "encerrar"
