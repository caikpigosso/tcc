"""Runner de um turno: sessão, histórico, idempotência e agendamento (RF01, RF04).

Banco em SQLite na memória; grafo, provedores de LLM e cliente de WhatsApp são
dublês. Nenhum teste toca a rede.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from datetime import datetime, timedelta, timezone
from functools import partial
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.agents.delivery import registrar_entrega
from app.agents.runner import (
    MSG_SEM_TOKEN,
    ServicosTurno,
    carregar_chaves,
    processar_turno,
    provedores_disponiveis,
    resolver_sessao,
)
from app.agents.state import Agendamento, Resposta
from app.config import Settings
from app.crypto import TokenCipher
from app.db import (
    Base,
    ConfiguracaoAPI,
    Mensagem,
    Remetente,
    SessaoEstudo,
    StatusSessao,
    TipoConteudo,
    Usuario,
)
from app.llm.base import RespostaLLM
from app.llm.providers import OpenaiProvider
from app.whatsapp.client import enviar_respostas
from tests.conftest import AGENTE_TESTE, agente_legado

AGORA = datetime(2026, 9, 10, 15, 0, tzinfo=timezone.utc)


# --------------------------------------------------------------------------- dublês
class ProvedorFalso:
    """Adaptador de LLM que nunca sai da máquina."""

    nome = "openai"

    def __init__(self) -> None:
        self.chamadas: list[str] = []

    async def complete(self, mensagens: list[Any], **kw: Any) -> RespostaLLM:
        self.chamadas.append(str(kw.get("perfil")))
        return RespostaLLM(texto="ok", provedor=self.nome, modelo="falso")


class GrafoFalso:
    """Devolve o estado recebido acrescido do patch roteirizado."""

    def __init__(self, *patches: dict[str, Any]) -> None:
        self._patches = list(patches)
        self.estados: list[dict[str, Any]] = []
        #: Config de cada invocação — é por onde os serviços injetados chegam aos nós.
        self.configs: list[Any] = []

    async def ainvoke(self, estado: dict[str, Any], config: Any = None) -> dict[str, Any]:
        self.estados.append(dict(estado))
        self.configs.append(config)
        saida = dict(estado)
        if self._patches:
            saida.update(self._patches.pop(0))
        return saida


class ClienteFalso:
    """Cliente de WhatsApp que só registra o que seria enviado."""

    def __init__(self) -> None:
        self.textos: list[tuple[str, str]] = []
        self.audios: list[tuple[str, bytes, str]] = []
        self.baixados: list[str] = []

    async def send_text(self, to: str, text: str) -> str:
        self.textos.append((to, text))
        return f"wamid.texto{len(self.textos)}"

    async def send_audio(self, to: str, audio: bytes, mime: str) -> str:
        self.audios.append((to, audio, mime))
        return f"wamid.audio{len(self.audios)}"

    async def download_media(self, media_id: str) -> tuple[bytes, str]:
        self.baixados.append(media_id)
        return b"audio-falso", "audio/ogg; codecs=opus"


# ------------------------------------------------------------------------ fixtures
@pytest.fixture
def settings() -> Settings:
    return Settings(_env_file=None)


@pytest_asyncio.fixture
async def fabrica_sessao() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Banco SQLite em memória compartilhado por todas as conexões do teste."""
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    await engine.dispose()


@pytest_asyncio.fixture
async def session(
    fabrica_sessao: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    async with fabrica_sessao() as s:
        yield s


@pytest_asyncio.fixture
async def usuario(session: AsyncSession, settings: Settings) -> Usuario:
    """Aluno com token de OpenAI cadastrado."""
    u = Usuario(
        id="u-1",
        nome="Aluno de Teste",
        telefone_whatsapp="5567999998888",
        email="aluno@exemplo.test",
        senha_hash="hash",
        idioma_alvo="en",
        idioma_materno="pt-BR",
        fuso_horario="America/Campo_Grande",
    )
    session.add(u)
    session.add(agente_legado(u.id))
    await session.flush()
    cipher = TokenCipher(settings.master_key)
    session.add(
        ConfiguracaoAPI(
            usuario_id=u.id,
            token_openai_criptografado=cipher.encrypt("sk-token-do-aluno", u.id),
            token_elevenlabs_criptografado=cipher.encrypt("el-token-do-aluno", u.id),
        )
    )
    await session.commit()
    return u


@pytest.fixture
def servicos(settings: Settings) -> Callable[..., ServicosTurno]:
    def _fazer(grafo: Any, agora: datetime = AGORA) -> ServicosTurno:
        return ServicosTurno(
            grafo=grafo,
            provedores={"openai": ProvedorFalso()},
            settings=settings,
            agora=lambda: agora,
        )

    return _fazer


async def _contar(session: AsyncSession, modelo: Any, **filtros: Any) -> int:
    stmt = select(func.count()).select_from(modelo)
    for coluna, valor in filtros.items():
        stmt = stmt.where(getattr(modelo, coluna) == valor)
    return int(await session.scalar(stmt) or 0)


async def _mensagens(session: AsyncSession) -> list[Mensagem]:
    return list((await session.scalars(select(Mensagem).order_by(Mensagem.enviada_em))).all())


# --------------------------------------------------------------------------- testes
async def test_turno_de_texto_ponta_a_ponta(
    session: AsyncSession, usuario: Usuario, servicos: Callable[..., ServicosTurno]
) -> None:
    grafo = GrafoFalso(
        {
            "respostas": [
                Resposta(tipo="correcao", texto="✏️ Correção"),
                Resposta(tipo="texto", texto="Nice! What did you eat?"),
            ]
        }
    )
    respostas = await processar_turno(
        session,
        usuario,
        texto="I has eat lunch",
        whatsapp_message_id="wamid.1",
        servicos=servicos(grafo),
    )

    assert [r.tipo for r in respostas] == ["correcao", "texto"]
    assert len(grafo.estados) == 1
    assert grafo.estados[0]["mensagem_texto"] == "I has eat lunch"
    await enviar_respostas(
        ClienteFalso(),
        usuario.telefone_whatsapp,
        respostas,
        on_sent=partial(registrar_entrega, session),
    )

    mensagens = await _mensagens(session)
    assert [(m.remetente, m.tipo_conteudo) for m in mensagens] == [
        (Remetente.ALUNO, TipoConteudo.TEXTO),
        (Remetente.AGENTE, TipoConteudo.CORRECAO),
        (Remetente.AGENTE, TipoConteudo.TEXTO),
    ]
    assert mensagens[0].whatsapp_message_id == "wamid.1"
    # Uma sessão foi aberta para o turno.
    assert await _contar(session, SessaoEstudo, status=StatusSessao.EM_ANDAMENTO) == 1


async def test_idempotencia_ignora_reenvio_da_meta(
    session: AsyncSession, usuario: Usuario, servicos: Callable[..., ServicosTurno]
) -> None:
    grafo = GrafoFalso(
        {"respostas": [Resposta(tipo="texto", texto="Hi!")]},
        {"respostas": [Resposta(tipo="texto", texto="Hi again!")]},
    )
    svc = servicos(grafo)

    primeira = await processar_turno(
        session, usuario, texto="hello", whatsapp_message_id="wamid.repetido", servicos=svc
    )
    await enviar_respostas(
        ClienteFalso(),
        usuario.telefone_whatsapp,
        primeira,
        on_sent=partial(registrar_entrega, session),
    )
    segunda = await processar_turno(
        session, usuario, texto="hello", whatsapp_message_id="wamid.repetido", servicos=svc
    )

    assert [r.texto for r in primeira] == ["Hi!"]
    assert segunda == []  # nada a reenviar
    assert len(grafo.estados) == 1  # o grafo não rodou de novo
    assert await _contar(session, Mensagem) == 2


async def test_reaproveita_sessao_ativa_recente(
    session: AsyncSession, usuario: Usuario, servicos: Callable[..., ServicosTurno]
) -> None:
    sessao = SessaoEstudo(
        agente_id=AGENTE_TESTE,
        id="s-ativa",
        usuario_id=usuario.id,
        data_agendada=AGORA - timedelta(minutes=20),
        status=StatusSessao.EM_ANDAMENTO,
    )
    session.add(sessao)
    session.add(
        Mensagem(
            sessao_id="s-ativa",
            remetente=Remetente.ALUNO,
            tipo_conteudo=TipoConteudo.TEXTO,
            conteudo_texto="oi",
            enviada_em=AGORA - timedelta(minutes=10),
        )
    )
    await session.commit()

    respostas = await processar_turno(
        session,
        usuario,
        texto="tudo bem?",
        servicos=servicos(GrafoFalso({"respostas": [Resposta(tipo="texto", texto="All good!")]})),
    )
    await enviar_respostas(
        ClienteFalso(),
        usuario.telefone_whatsapp,
        respostas,
        on_sent=partial(registrar_entrega, session),
    )

    assert await _contar(session, SessaoEstudo) == 1
    assert await _contar(session, Mensagem, sessao_id="s-ativa") == 3


async def test_abre_sessao_nova_apos_janela_de_inatividade(
    session: AsyncSession, usuario: Usuario, servicos: Callable[..., ServicosTurno]
) -> None:
    session.add(
        SessaoEstudo(
            agente_id=AGENTE_TESTE,
            id="s-velha",
            usuario_id=usuario.id,
            data_agendada=AGORA - timedelta(hours=3),
            status=StatusSessao.EM_ANDAMENTO,
        )
    )
    session.add(
        Mensagem(
            sessao_id="s-velha",
            remetente=Remetente.AGENTE,
            tipo_conteudo=TipoConteudo.TEXTO,
            conteudo_texto="See you!",
            enviada_em=AGORA - timedelta(hours=3),
        )
    )
    await session.commit()

    await processar_turno(
        session,
        usuario,
        texto="voltei",
        servicos=servicos(GrafoFalso({"respostas": [Resposta(tipo="texto", texto="Welcome!")]})),
    )

    velha = await session.get(SessaoEstudo, "s-velha")
    assert velha is not None and velha.status is StatusSessao.CONCLUIDA
    assert await _contar(session, SessaoEstudo, status=StatusSessao.EM_ANDAMENTO) == 1
    assert await _contar(session, Mensagem, sessao_id="s-velha") == 1


async def test_historico_em_ordem_e_ultimo_audio_do_agente(
    session: AsyncSession, usuario: Usuario, servicos: Callable[..., ServicosTurno]
) -> None:
    session.add(
        SessaoEstudo(
            agente_id=AGENTE_TESTE,
            id="s-hist",
            usuario_id=usuario.id,
            data_agendada=AGORA - timedelta(minutes=10),
            status=StatusSessao.EM_ANDAMENTO,
        )
    )
    roteiro = [
        (Remetente.ALUNO, TipoConteudo.TEXTO, "primeira do aluno", 9),
        (Remetente.AGENTE, TipoConteudo.TEXTO, "primeira do tutor", 8),
        (Remetente.AGENTE, TipoConteudo.AUDIO, "audio antigo do tutor", 7),
        (Remetente.AGENTE, TipoConteudo.AUDIO, "audio recente do tutor", 6),
        (Remetente.ALUNO, TipoConteudo.TEXTO, "segunda do aluno", 5),
        (Remetente.AGENTE, TipoConteudo.CORRECAO, "bloco de correcao", 4),
    ]
    for remetente, tipo, texto, atras in roteiro:
        session.add(
            Mensagem(
                sessao_id="s-hist",
                remetente=remetente,
                tipo_conteudo=tipo,
                conteudo_texto=texto,
                enviada_em=AGORA - timedelta(minutes=atras),
                whatsapp_message_id=f"wamid.historico{atras}",
            )
        )
    await session.commit()

    grafo = GrafoFalso({"respostas": [Resposta(tipo="texto", texto="ok")]})
    await processar_turno(session, usuario, texto="nova mensagem", servicos=servicos(grafo))

    estado = grafo.estados[0]
    assert [t.texto for t in estado["historico"]] == [
        "primeira do aluno",
        "primeira do tutor",
        "audio antigo do tutor",
        "audio recente do tutor",
        "segunda do aluno",
    ]
    assert [t.papel for t in estado["historico"]] == [
        "aluno",
        "agente",
        "agente",
        "agente",
        "aluno",
    ]
    assert estado["historico"][3].era_audio is True
    assert estado["ultimo_audio_agente"] == "audio recente do tutor"
    # A mensagem do turno não entra duas vezes no estado.
    assert "nova mensagem" not in [t.texto for t in estado["historico"]]


async def test_agendamento_confirmado_cria_sessao_pendente(
    session: AsyncSession, usuario: Usuario, servicos: Callable[..., ServicosTurno]
) -> None:
    quando = datetime(2026, 9, 11, 22, 0, tzinfo=timezone.utc)
    grafo = GrafoFalso(
        {
            "intencao": "agendar",
            "agendamento": Agendamento(
                data_hora=quando, recorrencia="diaria", topico="viagens", ambiguo=False
            ),
            "respostas": [Resposta(tipo="texto", texto="Combinado!")],
        }
    )
    await processar_turno(
        session, usuario, texto="me chama amanhã às 19h", servicos=servicos(grafo)
    )

    pendente = await session.scalar(
        select(SessaoEstudo).where(SessaoEstudo.status == StatusSessao.PENDENTE)
    )
    assert pendente is not None
    assert pendente.data_agendada.replace(tzinfo=timezone.utc) == quando
    assert pendente.topico_contexto == "viagens"
    assert pendente.recorrencia == "diaria"


async def test_agendamento_ambiguo_nao_cria_sessao(
    session: AsyncSession, usuario: Usuario, servicos: Callable[..., ServicosTurno]
) -> None:
    grafo = GrafoFalso(
        {
            "intencao": "agendar",
            "agendamento": Agendamento(data_hora=None, recorrencia=None, topico=None, ambiguo=True),
            "respostas": [Resposta(tipo="texto", texto="Me diz o horário exato.")],
        }
    )
    await processar_turno(session, usuario, texto="mais tarde", servicos=servicos(grafo))

    assert await _contar(session, SessaoEstudo, status=StatusSessao.PENDENTE) == 0


async def test_aluno_sem_token_recebe_orientacao(
    session: AsyncSession, settings: Settings, servicos: Callable[..., ServicosTurno]
) -> None:
    sem_token = Usuario(
        id="u-2",
        nome="Sem Token",
        telefone_whatsapp="5567911112222",
        email="semtoken@exemplo.test",
        senha_hash="hash",
    )
    session.add(sem_token)
    await session.commit()

    grafo = GrafoFalso({"respostas": [Resposta(tipo="texto", texto="não deveria chegar aqui")]})
    respostas = await processar_turno(session, sem_token, texto="hello", servicos=servicos(grafo))

    assert [r.texto for r in respostas] == [MSG_SEM_TOKEN]
    assert grafo.estados == []  # o grafo nem foi invocado
    await enviar_respostas(
        ClienteFalso(),
        sem_token.telefone_whatsapp,
        respostas,
        on_sent=partial(registrar_entrega, session),
    )
    # A orientação também fica no histórico do aluno.
    mensagens = await _mensagens(session)
    assert mensagens[-1].remetente is Remetente.AGENTE
    assert mensagens[-1].conteudo_texto == MSG_SEM_TOKEN


async def test_modo_proativo_nao_persiste_mensagem_do_aluno(
    session: AsyncSession, usuario: Usuario, servicos: Callable[..., ServicosTurno]
) -> None:
    sessao = SessaoEstudo(
        agente_id=AGENTE_TESTE,
        id="s-proativa",
        usuario_id=usuario.id,
        data_agendada=AGORA,
        status=StatusSessao.EM_ANDAMENTO,
        topico_contexto="viagens",
    )
    session.add(sessao)
    await session.commit()

    grafo = GrafoFalso({"respostas": [Resposta(tipo="texto", texto="Hey! Ready to practice?")]})
    respostas = await processar_turno(
        session,
        usuario,
        texto="",
        modo="proativo",
        sessao_estudo=sessao,
        servicos=servicos(grafo),
    )

    assert [r.texto for r in respostas] == ["Hey! Ready to practice?"]
    assert grafo.estados[0]["modo"] == "proativo"
    await enviar_respostas(
        ClienteFalso(),
        usuario.telefone_whatsapp,
        respostas,
        on_sent=partial(registrar_entrega, session),
    )
    assert await _contar(session, Mensagem, remetente=Remetente.ALUNO) == 0
    assert await _contar(session, Mensagem, remetente=Remetente.AGENTE) == 1


async def test_intencao_encerrar_conclui_a_sessao(
    session: AsyncSession, usuario: Usuario, servicos: Callable[..., ServicosTurno]
) -> None:
    grafo = GrafoFalso(
        {"intencao": "encerrar", "respostas": [Resposta(tipo="texto", texto="See you!")]}
    )
    await processar_turno(session, usuario, texto="tchau", servicos=servicos(grafo))

    sessao = await session.scalar(select(SessaoEstudo))
    assert sessao is not None and sessao.status is StatusSessao.CONCLUIDA


async def test_carregar_chaves_separa_llm_e_voz(
    session: AsyncSession, usuario: Usuario, settings: Settings
) -> None:
    chaves = await carregar_chaves(session, usuario, settings=settings)

    assert chaves.llm == {"openai": "sk-token-do-aluno"}
    assert chaves.voz == {"elevenlabs": "el-token-do-aluno"}
    assert chaves.chave_de("elevenlabs") == "el-token-do-aluno"
    assert chaves.chave_de("fishaudio") == ""
    assert chaves.chave_de(None) == ""


async def test_carregar_chaves_inclui_kimi_e_glm(
    session: AsyncSession, usuario: Usuario, settings: Settings
) -> None:
    """O dashboard aceita chave de Kimi e GLM; o turno precisa enxergá-las."""
    cfg = await session.scalar(
        select(ConfiguracaoAPI).where(ConfiguracaoAPI.usuario_id == usuario.id)
    )
    assert cfg is not None
    cipher = TokenCipher(settings.master_key)
    cfg.token_kimi_criptografado = cipher.encrypt("kimi-token", usuario.id)
    cfg.token_glm_criptografado = cipher.encrypt("glm-token", usuario.id)
    await session.commit()

    chaves = await carregar_chaves(session, usuario, settings=settings)

    assert chaves.llm == {
        "openai": "sk-token-do-aluno",
        "kimi": "kimi-token",
        "glm": "glm-token",
    }


def test_provedores_do_turno_sao_adaptadores_de_chat(settings: Settings) -> None:
    """Regressão: "openai" resolvia para o ``OpenaiEmbeddingProvider``.

    Os dois adaptadores se chamam "openai"; a busca por nome achava o de
    embeddings primeiro e todo turno com chave da OpenAI quebrava com
    ``AttributeError`` em ``complete``, sem nenhuma resposta ao aluno.
    """
    mapa = provedores_disponiveis(settings)

    assert isinstance(mapa["openai"], OpenaiProvider)
    assert all(callable(getattr(p, "complete", None)) for p in mapa.values())


async def test_resolver_sessao_cria_uma_unica_sessao(
    session: AsyncSession, usuario: Usuario
) -> None:
    primeira = await resolver_sessao(session, usuario, agora=AGORA)
    segunda = await resolver_sessao(session, usuario, agora=AGORA + timedelta(minutes=5))

    assert primeira.id == segunda.id
    assert await _contar(session, SessaoEstudo) == 1
