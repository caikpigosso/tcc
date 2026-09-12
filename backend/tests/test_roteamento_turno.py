"""Destino ativo e transferência entre agentes no turno (ADR-010).

Banco SQLite em memória; o grafo de ensino é dublê. O ponto de cada teste é
quem recebe a conversa, não o que o professor responde.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.agents.memory import carregar_memoria_dia
from app.agents.runner import ServicosTurno, processar_turno, resolver_sessao
from app.agents.state import Resposta
from app.config import Settings
from app.crypto import TokenCipher
from app.db import (
    AgenteEstudo,
    Base,
    ConfiguracaoAPI,
    Mensagem,
    RoteamentoConversa,
    SessaoEstudo,
    TipoAgente,
    Usuario,
)
from tests.conftest import AGENTE_TESTE, agente_legado
from tests.test_runner import AGORA, GrafoFalso, ProvedorFalso


# ------------------------------------------------------------------- fixtures
@pytest_asyncio.fixture
async def session() -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    fabrica = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    async with fabrica() as s:
        yield s
    await engine.dispose()


@pytest.fixture
def settings() -> Settings:
    return Settings(_env_file=None)


@pytest_asyncio.fixture
async def usuario(session: AsyncSession, settings: Settings) -> Usuario:
    u = Usuario(
        id="u-1",
        nome="Aluno de Teste",
        telefone_whatsapp="+5567999998888",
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
        )
    )
    await session.commit()
    return u


@pytest.fixture
def servicos(settings: Settings) -> Any:
    def _fazer(grafo: Any) -> ServicosTurno:
        return ServicosTurno(
            grafo=grafo,
            provedores={"openai": ProvedorFalso()},
            settings=settings,
            agora=lambda: AGORA,
        )

    return _fazer


AULA = {"respostas": [Resposta(tipo="texto", texto="Vamos praticar!")]}


@pytest_asyncio.fixture
async def espanhol(session: AsyncSession, usuario: Usuario) -> AgenteEstudo:
    """Segundo professor do aluno, como no caso real relatado."""
    # As datas são explícitas de propósito: o professor legado é o mais antigo,
    # e sem isso o desempate por id no SQLite elegeria o espanhol como legado.
    legado = await session.get(AgenteEstudo, AGENTE_TESTE)
    assert legado is not None
    legado.criado_em = AGORA - timedelta(days=2)
    agente = AgenteEstudo(
        id="ag-espanhol",
        usuario_id=usuario.id,
        nome="espanhol",
        identificador="espanhol",
        idioma="es",
        criado_em=AGORA - timedelta(days=1),
    )
    session.add(agente)
    session.add(
        AgenteEstudo(
            id="ag-recepcao",
            usuario_id=usuario.id,
            nome="Recepção",
            identificador="recepcao",
            idioma="pt-BR",
            tipo=TipoAgente.ROTEADOR,
            criado_em=AGORA - timedelta(days=2),
        )
    )
    await session.commit()
    return agente


async def _destino(session: AsyncSession, usuario_id: str) -> str | None:
    rota = await session.scalar(
        select(RoteamentoConversa).where(RoteamentoConversa.usuario_id == usuario_id)
    )
    return rota.agente_ativo_id if rota else None


# --------------------------------------------------------------- transferência


@pytest.mark.parametrize(
    "pedido",
    [
        "quero falar espanhol",
        # O caso real: aluno de inglês pede a troca no idioma que estuda.
        "I want to talk to the Spanish teacher",
    ],
)
async def test_pedido_transfere_e_o_roteador_confirma(
    session: AsyncSession, usuario: Usuario, espanhol: AgenteEstudo, servicos, pedido: str
) -> None:
    grafo = GrafoFalso(AULA)

    respostas = await processar_turno(session, usuario, texto=pedido, servicos=servicos(grafo))

    assert grafo.estados == [], "o grafo de ensino não deve rodar em um pedido de troca"
    assert len(respostas) == 1 and respostas[0].tipo == "texto"
    assert "espanhol" in respostas[0].texto.lower()
    assert await _destino(session, usuario.id) == espanhol.id


async def test_pedido_de_troca_nao_e_avaliado_como_tentativa_de_idioma(
    session: AsyncSession, usuario: Usuario, espanhol: AgenteEstudo, servicos
) -> None:
    """ADR-010: comando de roteamento não é tentativa no idioma alvo (RF02 fora)."""
    grafo = GrafoFalso({"respostas": [Resposta(tipo="correcao", texto="✏️ Correção")]})

    respostas = await processar_turno(
        session,
        usuario,
        texto="Okay, I like talk to instructor for Spanish, please.",
        servicos=servicos(grafo),
    )

    assert [r.tipo for r in respostas] == ["texto"]
    assert grafo.estados == []


async def test_frase_de_aula_nao_troca_de_professor(
    session: AsyncSession, usuario: Usuario, espanhol: AgenteEstudo, servicos
) -> None:
    grafo = GrafoFalso(AULA)

    respostas = await processar_turno(
        session, usuario, texto="I study English every day", servicos=servicos(grafo)
    )

    assert len(grafo.estados) == 1, "a aula segue com o professor atual"
    assert respostas[0].texto == "Vamos praticar!"
    assert await _destino(session, usuario.id) is None


async def test_pedido_ambiguo_pede_esclarecimento_sem_trocar(
    session: AsyncSession, usuario: Usuario, servicos
) -> None:
    """Dois professores do mesmo idioma: o roteador pergunta, não escolhe."""
    for id_, nome in (("ag-carmen", "Carmen"), ("ag-diego", "Diego")):
        session.add(
            AgenteEstudo(
                id=id_,
                usuario_id=usuario.id,
                nome=nome,
                identificador=nome.lower(),
                idioma="es",
                criado_em=AGORA,
            )
        )
    await session.commit()
    grafo = GrafoFalso(AULA)

    respostas = await processar_turno(
        session, usuario, texto="quero falar espanhol", servicos=servicos(grafo)
    )

    assert grafo.estados == [], "pedido ambíguo não inicia aula com ninguém"
    assert "Carmen" in respostas[0].texto and "Diego" in respostas[0].texto
    assert await _destino(session, usuario.id) is None


# ------------------------------------------------------------ isolamento


async def test_depois_da_troca_a_aula_corre_na_sessao_do_novo_agente(
    session: AsyncSession, usuario: Usuario, espanhol: AgenteEstudo, servicos
) -> None:
    await processar_turno(
        session, usuario, texto="quero falar espanhol", servicos=servicos(GrafoFalso())
    )
    grafo = GrafoFalso(AULA)

    await processar_turno(session, usuario, texto="Hola, buenos dias", servicos=servicos(grafo))

    sessao_id = grafo.estados[0]["sessao_id"]
    sessao = await session.get(SessaoEstudo, sessao_id)
    assert sessao is not None and sessao.agente_id == espanhol.id


async def test_memoria_do_dia_nao_atravessa_professores(
    session: AsyncSession, usuario: Usuario, espanhol: AgenteEstudo
) -> None:
    """Um professor não recebe a conversa do outro (ADR-010, histórico e memória)."""
    legado = await resolver_sessao(session, usuario, agora=AGORA)
    session.add(
        Mensagem(
            sessao_id=legado.id,
            remetente="aluno",
            tipo_conteudo="texto",
            conteudo_texto="segredo da aula de ingles",
            enviada_em=AGORA,
        )
    )
    await session.commit()

    outra = await resolver_sessao(session, usuario, agente=espanhol, agora=AGORA)
    memoria = await carregar_memoria_dia(session, usuario, outra, agora=AGORA)

    assert all("segredo" not in t.texto for t in memoria)


async def test_destino_ativo_fica_gravado_com_versao(
    session: AsyncSession, usuario: Usuario, espanhol: AgenteEstudo, servicos
) -> None:
    await processar_turno(
        session, usuario, texto="quero falar espanhol", servicos=servicos(GrafoFalso())
    )
    await processar_turno(
        session, usuario, texto="/agente professor", servicos=servicos(GrafoFalso())
    )

    rota = await session.scalar(
        select(RoteamentoConversa).where(RoteamentoConversa.usuario_id == usuario.id)
    )
    assert rota is not None
    assert rota.agente_ativo_id == AGENTE_TESTE
    assert rota.versao == 2, "cada transferência avança a versão do destino"
