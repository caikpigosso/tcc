"""Integração: webhook → runner → grafo **real** → envio (SPEC-RF01, SPEC-RF02).

Os demais testes exercitam cada camada com o grafo dublê. Aqui o
``construir_grafo()`` de verdade roda, com todos os nós e arestas condicionais:
é o que prova que as peças se encaixam — o roteamento por intenção, a ordem
"correção antes da resposta" e a persistência do turno.

O único dublê de fronteira é o provedor de LLM (roteirizado) e o cliente da
Meta. Nada aqui toca a rede.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest
import pytest_asyncio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.agents.graph import construir_grafo
from app.agents.runner import ServicosTurno
from app.config import Settings
from app.crypto import TokenCipher
from app.db import Base, ConfiguracaoAPI, Mensagem, Remetente, TipoConteudo, Usuario
from app.llm.base import RespostaLLM
from app.whatsapp import DependenciasWebhook, dependencias, router
from tests.conftest import RAGStub
from tests.test_runner import AGORA, ClienteFalso

TELEFONE = "5567999998888"

#: O que ``detectar_erro`` espera receber quando encontra um erro na frase.
CORRECAO_JSON = {
    "tem_erro": True,
    "trecho_original": "I has eat lunch",
    "trecho_corrigido": "I have eaten lunch",
    "explicacao": "Com 'I', usa-se 'have'; e o particípio de 'eat' é 'eaten'.",
    "categoria": "gramatica",
}

SEM_ERRO_JSON = {"tem_erro": False, "categoria": None}


class LLMRoteirizado:
    """Provedor de LLM que devolve respostas na ordem enfileirada.

    Registra cada chamada para as asserções: o grafo real precisa consultar o
    LLM na ordem certa (detectar erro e depois gerar a fala do tutor).
    """

    nome = "openai"

    def __init__(self, roteiro: list[str | dict[str, Any]]) -> None:
        self._roteiro = list(roteiro)
        self.chamadas: list[dict[str, Any]] = []

    async def complete(self, mensagens: list[Any], **kw: Any) -> RespostaLLM:
        self.chamadas.append({"perfil": kw.get("perfil"), "json_mode": kw.get("json_mode")})
        if not self._roteiro:
            raise AssertionError("O grafo pediu mais respostas do que o roteiro previa.")
        item = self._roteiro.pop(0)
        texto = json.dumps(item) if isinstance(item, dict) else item
        return RespostaLLM(texto=texto, provedor=self.nome, modelo="roteirizado")


# ------------------------------------------------------------------------ fixtures
@pytest.fixture
def settings() -> Settings:
    return Settings(_env_file=None)


@pytest_asyncio.fixture
async def fabrica_sessao() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    await engine.dispose()


@pytest_asyncio.fixture
async def aluno(fabrica_sessao: async_sessionmaker[AsyncSession], settings: Settings) -> Usuario:
    async with fabrica_sessao() as session:
        u = Usuario(
            id="u-int",
            nome="Aluna de Integração",
            telefone_whatsapp=f"+{TELEFONE}",
            email="integracao@exemplo.test",
            senha_hash="hash",
            idioma_alvo="en",
            idioma_materno="pt-BR",
        )
        session.add(u)
        await session.flush()
        cipher = TokenCipher(settings.master_key)
        session.add(
            ConfiguracaoAPI(
                usuario_id=u.id, token_openai_criptografado=cipher.encrypt("sk-x", u.id)
            )
        )
        await session.commit()
        return u


@pytest.fixture
def montar(
    fabrica_sessao: async_sessionmaker[AsyncSession], settings: Settings
) -> Callable[..., tuple[DependenciasWebhook, ClienteFalso]]:
    def _fazer(llm: LLMRoteirizado) -> tuple[DependenciasWebhook, ClienteFalso]:
        cliente = ClienteFalso()
        deps = DependenciasWebhook(
            abrir_sessao=fabrica_sessao,
            cliente=cliente,
            stt=None,
            tts=None,
            servicos=ServicosTurno(
                grafo=construir_grafo(),  # o grafo REAL, não um dublê
                provedores={"openai": llm},
                settings=settings,
                agora=lambda: AGORA,
                # Explícito de propósito: sem isto o runner monta o RAG padrão,
                # que abre sessão no banco da aplicação e quebra a hermeticidade.
                rag=RAGStub(),
            ),
        )
        return deps, cliente

    return _fazer


@pytest.fixture
def enviar(settings: Settings) -> Callable[[DependenciasWebhook, str, str], Any]:
    def _fazer(deps: DependenciasWebhook, texto: str, wamid: str) -> Any:
        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[dependencias] = lambda: deps
        corpo = json.dumps(
            {
                "object": "whatsapp_business_account",
                "entry": [
                    {
                        "id": "123",
                        "changes": [
                            {
                                "field": "messages",
                                "value": {
                                    "messaging_product": "whatsapp",
                                    "messages": [
                                        {
                                            "from": TELEFONE,
                                            "id": wamid,
                                            "type": "text",
                                            "text": {"body": texto},
                                        }
                                    ],
                                },
                            }
                        ],
                    }
                ],
            }
        ).encode()
        assinatura = hmac.new(
            settings.whatsapp_app_secret.encode(), corpo, hashlib.sha256
        ).hexdigest()
        return TestClient(app).post(
            "/webhook/whatsapp",
            content=corpo,
            headers={
                "X-Hub-Signature-256": f"sha256={assinatura}",
                "Content-Type": "application/json",
            },
        )

    return _fazer


# --------------------------------------------------------------------------- testes
async def test_frase_com_erro_gera_correcao_antes_da_resposta(
    aluno: Usuario,
    montar: Callable[..., tuple[DependenciasWebhook, ClienteFalso]],
    enviar: Callable[..., Any],
) -> None:
    """O caminho principal do RF02: correção primeiro, depois a fala do tutor."""
    llm = LLMRoteirizado([CORRECAO_JSON, "Nice! What did you have?"])
    deps, cliente = montar(llm)

    resp = enviar(deps, "I has eat lunch", "wamid.int1")

    assert resp.status_code == 200
    enviados = [texto for _, texto in cliente.textos]
    assert len(enviados) == 2, f"esperava correção + resposta, veio {enviados}"

    # A correção vem primeiro e carrega o trecho corrigido (SPEC-RF02 §4).
    assert "I have eaten lunch" in enviados[0]
    assert enviados[1] == "Nice! What did you have?"

    # O grafo consultou o LLM duas vezes: detectar erro (JSON) e gerar resposta.
    assert [c["json_mode"] for c in llm.chamadas] == [True, False]


async def test_frase_correta_nao_gera_correcao(
    aluno: Usuario,
    montar: Callable[..., tuple[DependenciasWebhook, ClienteFalso]],
    enviar: Callable[..., Any],
) -> None:
    """Sem erro, o aluno recebe só a resposta — nada de bloco de correção."""
    llm = LLMRoteirizado([SEM_ERRO_JSON, "Sounds great! Tell me more."])
    deps, cliente = montar(llm)

    enviar(deps, "I had lunch with my sister", "wamid.int2")

    enviados = [texto for _, texto in cliente.textos]
    assert enviados == ["Sounds great! Tell me more."]


async def test_turno_completo_e_persistido(
    aluno: Usuario,
    fabrica_sessao: async_sessionmaker[AsyncSession],
    montar: Callable[..., tuple[DependenciasWebhook, ClienteFalso]],
    enviar: Callable[..., Any],
) -> None:
    """A mensagem do aluno e as duas respostas do agente vão para o banco."""
    llm = LLMRoteirizado([CORRECAO_JSON, "Nice! What did you have?"])
    deps, _ = montar(llm)

    enviar(deps, "I has eat lunch", "wamid.int3")

    async with fabrica_sessao() as session:
        linhas = list((await session.scalars(select(Mensagem).order_by(Mensagem.enviada_em))).all())

    assert [m.remetente for m in linhas] == [Remetente.ALUNO, Remetente.AGENTE, Remetente.AGENTE]
    assert linhas[0].conteudo_texto == "I has eat lunch"
    assert linhas[0].whatsapp_message_id == "wamid.int3"
    # A correção é persistida com o tipo próprio, não como texto comum.
    assert linhas[1].tipo_conteudo is TipoConteudo.CORRECAO
    assert linhas[2].tipo_conteudo is TipoConteudo.TEXTO


async def test_encerramento_despede_sem_chamar_o_llm(
    aluno: Usuario,
    montar: Callable[..., tuple[DependenciasWebhook, ClienteFalso]],
    enviar: Callable[..., Any],
) -> None:
    """A heurística de intenção desvia para ``encerrar_sessao`` sem gastar LLM."""
    llm = LLMRoteirizado([])  # qualquer chamada ao LLM estoura o roteiro vazio
    deps, cliente = montar(llm)

    enviar(deps, "bye", "wamid.int4")

    assert llm.chamadas == []
    enviados = [texto for _, texto in cliente.textos]
    assert len(enviados) == 1
    assert "See you next time" in enviados[0]
