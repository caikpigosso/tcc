"""Execução de um turno completo de conversa (RF01, RF02, RF04).

Ponte entre as bordas (webhook do WhatsApp, scheduler) e o grafo LangGraph.
Runner, memória e confirmação de entrega acessam o banco; os nós continuam
puros e recebem serviços por injeção via ``config["configurable"]``.

Responsabilidades de :func:`processar_turno`, na ordem:

1. descartar reenvios da Meta pelo ``whatsapp_message_id`` (idempotência);
2. resolver a sessão de estudo ativa (ou abrir uma nova após a janela de inatividade);
3. montar histórico, memória do dia e ``ultimo_audio_agente``;
4. persistir a mensagem recebida;
5. montar o ``LLMRouter`` com os tokens do aluno descriptografados;
6. invocar o grafo;
7. persistir o agendamento extraído (RF04);
8. devolver as respostas para quem for enviá-las.

O envio ao WhatsApp **não** acontece aqui: este módulo devolve a lista de
``Resposta`` e quem chamou (webhook ou scheduler) entrega ao aluno. Assim o
turno inteiro é testável sem rede.
"""

from __future__ import annotations

import importlib
import logging
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from typing import Any, cast

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.graph import construir_grafo
from app.agents.identity import garantir_identidades
from app.agents.memory import carregar_memoria_dia
from app.agents.routing import (
    Encaminhamento,
    confirmacao,
    encaminhar,
    esclarecimento,
    fixar_destino,
    roteador_de,
)
from app.agents.segments import resposta_segura, snapshot_configuracao
from app.agents.services import RAGService, TarefasEmSegundoPlano
from app.agents.state import Agendamento, Modo, Resposta, Turno, estado_inicial
from app.config import Settings, get_settings
from app.crypto import CryptoError, TokenCipher
from app.db import (
    AgenteEstudo,
    ConfiguracaoAPI,
    Mensagem,
    Remetente,
    SessaoEstudo,
    StatusSessao,
    TipoConteudo,
    Usuario,
)
from app.llm.base import EmbeddingProvider, LLMError, LLMProvider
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


def _embedding_de(settings: Settings) -> EmbeddingProvider | None:
    """Provedor de embeddings do RAG conforme ``EMBEDDING_PROVIDER`` (ADR-005).

    Não sai do mapa de provedores de chat: o provedor local não está lá, e o
    ``OpenaiProvider`` de chat não gera embeddings — quem gera é o
    ``OpenaiEmbeddingProvider``. Resolver pelo mapa de chat devolvia ``None`` em
    toda configuração, e o RAG ficava mudo sem ninguém perceber.

    Import local: mantém ``agents`` importável sem os adaptadores concretos. A
    construção é barata — o modelo local só carrega no primeiro ``embed``, e o
    ``lifespan`` aquece antes para o primeiro turno não pagar a carga.
    """
    try:
        from app.llm.providers import embedding_padrao

        return embedding_padrao(settings)
    except Exception as exc:  # noqa: BLE001 — sem embeddings o turno segue sem RAG
        log.warning("Provedor de embeddings indisponível: %s", exc)
        return None


def _rag_de(roteador: LLMRouter) -> RAGService | None:
    """Serviço de RAG do turno (RF05), já com as chaves do aluno no roteador.

    Recebe uma **fábrica** de sessão, não a sessão do turno: a indexação roda em
    segundo plano, depois que a sessão do request já fechou.
    """
    if roteador.dimensoes_embedding is None:
        return None
    try:
        from app.db import SessionLocal
        from app.rag.retriever import RAGService as RAGConcreto

        return RAGConcreto(roteador, SessionLocal)
    except Exception as exc:  # noqa: BLE001 — sem RAG o turno responde sem material
        log.warning("Serviço de RAG indisponível: %s", exc)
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
    agente: AgenteEstudo | None = None,
    agora: datetime,
    janela: timedelta = JANELA_SESSAO,
) -> SessaoEstudo:
    """Reaproveita a sessão em andamento **daquele agente** ou abre uma nova.

    A sessão em andamento é reaproveitada enquanto houver atividade dentro de
    ``janela`` (padrão: 30 min). Passado esse tempo ela é encerrada e a conversa
    seguinte começa em uma sessão nova — assim o histórico enviado ao LLM não
    mistura assuntos de dias diferentes.

    O recorte é por agente (ADR-010): cada professor tem a própria sessão, e
    voltar a um deles retoma a conversa que ficou aberta com ele. Sem ``agente``
    vale o professor legado, que é o dono de tudo que antecede a ADR.
    """
    agente = agente or await garantir_identidades(session, usuario)
    atual = await session.scalar(
        select(SessaoEstudo)
        .where(
            SessaoEstudo.usuario_id == usuario.id,
            SessaoEstudo.agente_id == agente.id,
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
        agente_id=agente.id,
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
            or_(
                Mensagem.remetente != Remetente.AGENTE,
                Mensagem.tipo_conteudo != TipoConteudo.AUDIO,
                func.length(func.trim(Mensagem.whatsapp_message_id)) > 0,
            ),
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
            idioma=m.idioma,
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
            func.length(func.trim(Mensagem.whatsapp_message_id)) > 0,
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
    session: AsyncSession,
    usuario: Usuario,
    agendamento: Agendamento | None,
    *,
    agente_id: str,
) -> SessaoEstudo | None:
    """Grava a sessão pendente prometida ao aluno (RF04 §4).

    Pedido ambíguo ("mais tarde") não vira sessão: o grafo já respondeu pedindo
    o horário exato.
    """
    if agendamento is None or agendamento.ambiguo or agendamento.data_hora is None:
        return None
    nova = SessaoEstudo(
        usuario_id=usuario.id,
        agente_id=agente_id,
        data_agendada=com_fuso(agendamento.data_hora),
        status=StatusSessao.PENDENTE,
        topico_contexto=agendamento.topico,
        recorrencia=agendamento.recorrencia,
    )
    session.add(nova)
    log.info("Sessão pendente criada para o usuário %s.", usuario.id)
    return nova


# ---------------------------------------------------------------------------- turno
async def _turno_do_roteador(
    session: AsyncSession,
    usuario: Usuario,
    encaminhamento: Encaminhamento,
    *,
    texto: str,
    era_audio: bool,
    whatsapp_message_id: str | None,
    url_audio: str | None,
    agora: datetime,
) -> list[Resposta]:
    """Confirma a transferência ou pede esclarecimento, sem acionar a aula.

    O pedido de troca fica no histórico do roteador, não no do professor: para
    o professor ele não é conversa de aula, e o corretor (RF02) não deve avaliá-lo
    como tentativa no idioma alvo. A resposta é texto e não custa chamada de LLM.
    """
    sessao = await resolver_sessao(
        session, usuario, agente=await roteador_de(session, usuario), agora=agora
    )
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
    if encaminhamento.ambiguo:
        aviso = esclarecimento(encaminhamento.candidatos, usuario.idioma_materno)
    else:
        await fixar_destino(session, usuario.id, encaminhamento.agente.id)
        aviso = confirmacao(encaminhamento.agente, usuario.idioma_materno)
    await session.flush()
    resposta = Resposta(
        tipo="texto", texto=aviso, mensagem_id=str(uuid.uuid4()), sessao_id=sessao.id
    )
    await session.commit()
    return [resposta]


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
    configuracao_voz, voz_configuracao_invalida = snapshot_configuracao(
        usuario.configuracao_voz_json
    )
    idioma_materno, idioma_alvo, preferencia_audio = (
        usuario.idioma_materno,
        usuario.idioma_alvo,
        usuario.preferencia_audio,
    )

    if whatsapp_message_id and await _ja_processada(session, whatsapp_message_id):
        log.info("Evento %s já processado; reenvio ignorado.", whatsapp_message_id)
        return []

    # Antes de qualquer coisa, de quem é este turno. O scheduler já chega com a
    # sessão do agente agendado, então só a conversa reativa passa pelo roteador.
    encaminhamento: Encaminhamento | None = None
    if sessao_estudo is None and modo == "reativo":
        encaminhamento = await encaminhar(session, usuario, texto)
        if encaminhamento.do_roteador:
            return await _turno_do_roteador(
                session,
                usuario,
                encaminhamento,
                texto=texto,
                era_audio=era_audio,
                whatsapp_message_id=whatsapp_message_id,
                url_audio=url_audio,
                agora=agora,
            )

    sessao = sessao_estudo or await resolver_sessao(
        session,
        usuario,
        agente=encaminhamento.agente if encaminhamento else None,
        agora=agora,
    )

    # O histórico é lido antes de gravar a mensagem nova: ela entra no estado
    # como `mensagem_texto`, não como turno anterior.
    historico = await _carregar_historico(session, sessao.id)
    memoria_dia = await carregar_memoria_dia(session, usuario, sessao, agora=agora)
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
        embedding=svc.embedding if svc.embedding is not None else _embedding_de(settings),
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
                idioma_alvo=idioma_alvo,
                idioma_materno=idioma_materno,
                mensagem_texto=texto,
                mensagem_era_audio=era_audio,
                modo=modo,
                historico=historico,
                memoria_dia=memoria_dia,
                ultimo_audio_agente=ultimo_audio,
                # Preferência salva pelo aluno no painel: o nó `gerar_resposta` a
                # combina com `mensagem_era_audio` (SPEC-RF01 §4) e é ela, sozinha,
                # que decide o formato da sessão proativa (RF04 §7).
                preferencia_audio=preferencia_audio,
                configuracao_voz=configuracao_voz,
                voz_configuracao_invalida=voz_configuracao_invalida,
            ),
        )
        metricas.registrar_saida(
            respostas=len(respostas),
            houve_correcao=any(r.tipo == "correcao" for r in respostas),
            em_audio=any(r.tipo == "audio" for r in respostas),
        )

    _persistir_agendamento(session, usuario, agendamento, agente_id=sessao.agente_id)

    respostas = [
        replace(resposta, mensagem_id=str(uuid.uuid4()), sessao_id=sessao.id)
        for resposta in respostas
    ]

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
    rag = svc.rag if svc.rag is not None else _rag_de(roteador)
    if rag is not None:
        configuravel["rag"] = rag
    if svc.tarefas is not None:
        configuravel["tarefas"] = svc.tarefas

    grafo = svc.grafo if svc.grafo is not None else grafo_padrao()
    try:
        saida = await grafo.ainvoke(estado, config={"configurable": configuravel})
    except SemProvedorDisponivel:
        log.info("Nenhum provedor atendeu ao perfil pedido; respondendo com orientação.")
        return [Resposta(tipo="texto", texto=MSG_SEM_TOKEN)], None, False
    except LLMError as exc:
        log.warning(
            "Grafo interrompido por %s; respondendo com aviso em texto.",
            type(exc).__name__,
        )
        return [resposta_segura(estado, "apoio")], None, False

    respostas = cast(list[Resposta], list(saida.get("respostas") or []))
    agendamento = cast("Agendamento | None", saida.get("agendamento"))
    return respostas, agendamento, saida.get("intencao") == "encerrar"
