"""Rotas /tokens (RF06): validação da chave no provedor antes de cifrar e salvar.

Cobre o contrato HTTP de ``PUT /tokens/{provedor}`` depois da SPEC-RF06 §7: o
backend confere a credencial com uma chamada barata ao provedor e só grava se ela
for aceita. Os três desfechos viram status diferentes — 200 (aceita), 422
(recusada) e 502 (não deu para conferir) — e em nenhum deles o token do aluno
aparece no corpo da resposta.

Nenhum teste toca a rede: todo HTTP passa por ``httpx.MockTransport``, injetado na
dependência ``get_validadores`` do próprio router. O banco é SQLite em memória.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Annotated

import httpx
import pytest
import pytest_asyncio
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api import tokens
from app.auth.deps import get_current_user
from app.config import Settings
from app.crypto import TokenCipher
from app.db import Base, ConfiguracaoAPI, Usuario, get_session
from app.llm.providers.anthropic_provider import URL_MODELOS_ANTHROPIC
from app.llm.providers.deepseek_provider import URL_MODELOS_DEEPSEEK
from app.llm.providers.openai_provider import (
    TIMEOUT_PADRAO as LLM_TIMEOUT_PADRAO,
)
from app.llm.providers.openai_provider import (
    TIMEOUT_VALIDACAO as LLM_TIMEOUT_VALIDACAO,
)
from app.llm.providers.openai_provider import URL_MODELOS_OPENAI
from app.voice.stt import (
    ELEVENLABS_CREDENCIAL_URL,
    FISHAUDIO_CREDENCIAL_URL,
)
from app.voice.stt import (
    TIMEOUT_PADRAO as VOZ_TIMEOUT_PADRAO,
)
from app.voice.stt import (
    TIMEOUT_VALIDACAO as VOZ_TIMEOUT_VALIDACAO,
)

USUARIO_ID = "u-tokens"

#: Token de propósito sem cara de chave (não começa com ``sk-``): assim as
#: asserções de vazamento não podem passar "de graça" pela regex de redação — só a
#: substituição do valor exato salva o adaptador.
TOKEN = "cred-do-aluno-9f8e7d6c5b4a"

#: Corpo de sucesso genérico: qualquer 2xx basta para a chave ser considerada boa.
OK = {"object": "list", "data": []}


# ------------------------------------------------------------------------ dublês
class Servidor:
    """Servidor HTTP falso: registra as requisições e devolve o que foi roteirizado."""

    def __init__(self) -> None:
        self.requisicoes: list[httpx.Request] = []
        self.resposta: httpx.Response | Exception = httpx.Response(200, json=OK)
        self.transport = httpx.MockTransport(self._responder)

    def devolve(self, resposta: httpx.Response | Exception) -> None:
        """Define o que o provedor vai responder na próxima requisição."""
        self.resposta = resposta

    def _responder(self, requisicao: httpx.Request) -> httpx.Response:
        self.requisicoes.append(requisicao)
        if isinstance(self.resposta, Exception):
            raise self.resposta
        return self.resposta

    @property
    def ultima(self) -> httpx.Request:
        assert self.requisicoes, "nenhuma requisição HTTP chegou ao provedor"
        return self.requisicoes[-1]


# ---------------------------------------------------------------------- fixtures
@pytest.fixture
def settings() -> Settings:
    return Settings(_env_file=None)


@pytest.fixture
def servidor() -> Servidor:
    return Servidor()


@pytest_asyncio.fixture
async def fabrica() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Banco em memória com um aluno cadastrado e nenhuma configuração de API."""
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sessoes = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    async with sessoes() as sessao:
        sessao.add(
            Usuario(
                id=USUARIO_ID,
                nome="Aluno de Teste",
                telefone_whatsapp="+5567999991111",
                email="aluno@exemplo.com",
                senha_hash="hash",
            )
        )
        await sessao.commit()
    yield sessoes
    await engine.dispose()


@pytest_asyncio.fixture
async def cliente(
    fabrica: async_sessionmaker[AsyncSession], servidor: Servidor
) -> AsyncIterator[AsyncClient]:
    """Cliente HTTP do router ``/tokens``, autenticado como o aluno da fixture.

    A dependência ``get_validadores`` é sobrescrita pelos mesmos adaptadores de
    produção, só que com o transporte falso: o código de validação exercitado é o
    real, mas nenhum pacote sai da máquina.
    """

    async def _sessao() -> AsyncIterator[AsyncSession]:
        async with fabrica() as s:
            yield s

    async def _usuario_atual(sessao: Annotated[AsyncSession, Depends(get_session)]) -> Usuario:
        aluno = await sessao.get(Usuario, USUARIO_ID)
        assert aluno is not None
        return aluno

    app = FastAPI()
    app.include_router(tokens.router)
    app.dependency_overrides[get_session] = _sessao
    app.dependency_overrides[get_current_user] = _usuario_atual
    app.dependency_overrides[tokens.get_validadores] = lambda: tokens.adaptadores_de_validacao(
        servidor.transport
    )

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://teste") as http:
        yield http


# --------------------------------------------------------------------- auxiliares
async def _config(fabrica: async_sessionmaker[AsyncSession]) -> ConfiguracaoAPI | None:
    async with fabrica() as s:
        return (await s.execute(select(ConfiguracaoAPI))).scalars().one_or_none()


async def _dump(fabrica: async_sessionmaker[AsyncSession]) -> str:
    """Concatena tudo que está gravado na tabela de tokens, como um dump faria."""
    cfg = await _config(fabrica)
    if cfg is None:
        return ""
    colunas = (
        f"{tokens._col_token(p)}={getattr(cfg, tokens._col_token(p))}"
        f"|{tokens._col_ultimos4(p)}={getattr(cfg, tokens._col_ultimos4(p))}"
        for p in tokens._PROVEDORES
    )
    return "\n".join(colunas)


# ------------------------------------------------------------------- chave aceita
async def test_chave_valida_e_salva_e_devolve_os_ultimos4(
    cliente: AsyncClient, fabrica: async_sessionmaker[AsyncSession]
) -> None:
    resposta = await cliente.put("/tokens/openai", json={"token": TOKEN})

    assert resposta.status_code == 200
    corpo = resposta.json()
    assert corpo["provedor"] == "openai"
    assert corpo["ativo"] is True
    assert corpo["ultimos4"] == TOKEN[-4:]

    cfg = await _config(fabrica)
    assert cfg is not None
    assert cfg.token_openai_criptografado
    assert cfg.ultimos4_openai == TOKEN[-4:]


async def test_valor_salvo_no_banco_esta_cifrado(
    cliente: AsyncClient, fabrica: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    """RNF01: um dump do banco não pode conter o token em claro."""
    await cliente.put("/tokens/openai", json={"token": TOKEN})

    cfg = await _config(fabrica)
    assert cfg is not None
    guardado = cfg.token_openai_criptografado
    assert guardado is not None
    assert guardado != TOKEN
    assert TOKEN not in await _dump(fabrica)
    # E continua sendo o token do aluno: decifra de volta com a chave mestra.
    assert TokenCipher(settings.master_key).decrypt(guardado, USUARIO_ID) == TOKEN


async def test_listar_mostra_ativo_e_ultimos4_sem_o_valor(cliente: AsyncClient) -> None:
    await cliente.put("/tokens/openai", json={"token": TOKEN})

    resposta = await cliente.get("/tokens")

    assert resposta.status_code == 200
    assert TOKEN not in resposta.text
    por_provedor = {item["provedor"]: item for item in resposta.json()}
    assert sorted(por_provedor) == sorted(tokens._PROVEDORES)
    assert por_provedor["openai"] == {
        "provedor": "openai",
        "ativo": True,
        "ultimos4": TOKEN[-4:],
        "atualizado_em": por_provedor["openai"]["atualizado_em"],
    }
    assert por_provedor["anthropic"]["ativo"] is False


# ------------------------------------------------------- endpoint de cada provedor
@pytest.mark.parametrize(
    ("provedor", "url"),
    [
        ("openai", URL_MODELOS_OPENAI),
        ("deepseek", URL_MODELOS_DEEPSEEK),
        ("anthropic", URL_MODELOS_ANTHROPIC),
        ("elevenlabs", ELEVENLABS_CREDENCIAL_URL),
        ("fishaudio", FISHAUDIO_CREDENCIAL_URL),
    ],
)
async def test_validacao_usa_get_no_endpoint_barato_do_provedor(
    cliente: AsyncClient, servidor: Servidor, provedor: str, url: str
) -> None:
    """Nunca uma geração de verdade: só ``GET`` em listagem/metadados."""
    await cliente.put(f"/tokens/{provedor}", json={"token": TOKEN})

    assert len(servidor.requisicoes) == 1
    assert servidor.ultima.method == "GET"
    assert str(servidor.ultima.url) == url
    assert not servidor.ultima.content


@pytest.mark.parametrize("provedor", ["openai", "deepseek"])
async def test_openai_e_deepseek_autenticam_com_bearer(
    cliente: AsyncClient, servidor: Servidor, provedor: str
) -> None:
    await cliente.put(f"/tokens/{provedor}", json={"token": TOKEN})

    assert servidor.ultima.headers["authorization"] == f"Bearer {TOKEN}"


async def test_anthropic_autentica_com_x_api_key_e_versao(
    cliente: AsyncClient, servidor: Servidor
) -> None:
    await cliente.put("/tokens/anthropic", json={"token": TOKEN})

    cabecalhos = servidor.ultima.headers
    assert cabecalhos["x-api-key"] == TOKEN
    assert cabecalhos["anthropic-version"] == "2023-06-01"
    assert "authorization" not in cabecalhos


async def test_elevenlabs_autentica_com_xi_api_key(
    cliente: AsyncClient, servidor: Servidor
) -> None:
    await cliente.put("/tokens/elevenlabs", json={"token": TOKEN})

    assert servidor.ultima.headers["xi-api-key"] == TOKEN


async def test_fishaudio_autentica_com_bearer(cliente: AsyncClient, servidor: Servidor) -> None:
    await cliente.put("/tokens/fishaudio", json={"token": TOKEN})

    assert servidor.ultima.headers["authorization"] == f"Bearer {TOKEN}"


async def test_todo_provedor_suportado_tem_validador() -> None:
    assert sorted(tokens.adaptadores_de_validacao()) == sorted(tokens._PROVEDORES)


# ----------------------------------------------------------------- chave recusada
@pytest.mark.parametrize("provedor", ["openai", "anthropic", "deepseek", "elevenlabs", "fishaudio"])
@pytest.mark.parametrize("status", [401, 403])
async def test_chave_recusada_devolve_422_e_nao_salva_nada(
    cliente: AsyncClient,
    fabrica: async_sessionmaker[AsyncSession],
    servidor: Servidor,
    provedor: str,
    status: int,
) -> None:
    servidor.devolve(
        httpx.Response(status, json={"error": {"message": f"Invalid API key: {TOKEN}"}})
    )

    resposta = await cliente.put(f"/tokens/{provedor}", json={"token": TOKEN})

    assert resposta.status_code == 422
    assert provedor in resposta.json()["detail"]
    assert "recusou" in resposta.json()["detail"]
    # Nem a linha de configuração chegou a ser criada.
    assert await _config(fabrica) is None


async def test_chave_recusada_nao_ecoa_o_token_na_resposta(
    cliente: AsyncClient, servidor: Servidor
) -> None:
    """O provedor devolve o token na mensagem de erro; ele não pode chegar ao aluno."""
    servidor.devolve(httpx.Response(401, json={"error": {"message": f"key {TOKEN} revoked"}}))

    resposta = await cliente.put("/tokens/openai", json={"token": TOKEN})

    assert resposta.status_code == 422
    assert TOKEN not in resposta.text
    # E nem o texto que o provedor escreveu vaza para o dashboard.
    assert "revoked" not in resposta.text


# ------------------------------------------------------------ provedor indisponível
@pytest.mark.parametrize(
    "falha",
    [
        httpx.Response(500, text="upstream boom"),
        httpx.Response(503, text="overloaded"),
        httpx.Response(429, json={"error": {"message": "slow down"}}),
        httpx.ConnectTimeout("estourou"),
        httpx.ReadTimeout("estourou"),
        httpx.ConnectError("dns falhou"),
    ],
)
@pytest.mark.parametrize("provedor", ["openai", "elevenlabs"])
async def test_provedor_indisponivel_devolve_502_e_nao_salva(
    cliente: AsyncClient,
    fabrica: async_sessionmaker[AsyncSession],
    servidor: Servidor,
    falha: httpx.Response | Exception,
    provedor: str,
) -> None:
    """Não é culpa do aluno: 422 aqui seria acusar de errada uma chave possivelmente boa."""
    servidor.devolve(falha)

    resposta = await cliente.put(f"/tokens/{provedor}", json={"token": TOKEN})

    assert resposta.status_code == 502
    detalhe = resposta.json()["detail"]
    assert provedor in detalhe
    assert "Nada foi salvo" in detalhe
    assert TOKEN not in resposta.text
    assert await _config(fabrica) is None


async def test_indisponibilidade_nao_apaga_o_token_anterior(
    cliente: AsyncClient, fabrica: async_sessionmaker[AsyncSession], servidor: Servidor
) -> None:
    """Falhar a troca não pode deixar o aluno sem o token que já funcionava."""
    await cliente.put("/tokens/openai", json={"token": TOKEN})
    anterior = (await _config(fabrica)).token_openai_criptografado  # type: ignore[union-attr]
    servidor.devolve(httpx.Response(500, text="boom"))

    resposta = await cliente.put("/tokens/openai", json={"token": "outro-token-qualquer"})

    assert resposta.status_code == 502
    cfg = await _config(fabrica)
    assert cfg is not None
    assert cfg.token_openai_criptografado == anterior
    assert cfg.ultimos4_openai == TOKEN[-4:]


# ------------------------------------------------------------ token nunca vaza
@pytest.mark.parametrize(
    "resultado",
    [
        httpx.Response(200, json=OK),
        httpx.Response(401, json={"error": {"message": f"bad key {TOKEN}"}}),
        httpx.Response(500, text=f"upstream saw {TOKEN}"),
        httpx.ConnectTimeout("estourou"),
    ],
)
async def test_token_nao_aparece_em_nenhuma_resposta(
    cliente: AsyncClient, servidor: Servidor, resultado: httpx.Response | Exception
) -> None:
    servidor.devolve(resultado)

    resposta = await cliente.put("/tokens/openai", json={"token": TOKEN})

    assert TOKEN not in resposta.text
    assert TOKEN not in str(dict(resposta.headers))


# ------------------------------------------------------------------------ timeout
def test_timeout_de_validacao_e_menor_que_o_das_chamadas_normais() -> None:
    """O aluno espera na frente do formulário: validação lenta trava o dashboard."""
    assert LLM_TIMEOUT_VALIDACAO < LLM_TIMEOUT_PADRAO
    assert VOZ_TIMEOUT_VALIDACAO.read is not None
    assert VOZ_TIMEOUT_PADRAO.read is not None
    assert VOZ_TIMEOUT_VALIDACAO.read < VOZ_TIMEOUT_PADRAO.read
    assert LLM_TIMEOUT_VALIDACAO <= 10.0


# ------------------------------------------------------------------------- DELETE
async def test_delete_remove_o_token(
    cliente: AsyncClient, fabrica: async_sessionmaker[AsyncSession]
) -> None:
    await cliente.put("/tokens/openai", json={"token": TOKEN})

    resposta = await cliente.delete("/tokens/openai")

    assert resposta.status_code == 204
    cfg = await _config(fabrica)
    assert cfg is not None
    assert cfg.token_openai_criptografado is None
    assert cfg.ultimos4_openai is None


async def test_delete_sem_token_cadastrado_devolve_404(cliente: AsyncClient) -> None:
    resposta = await cliente.delete("/tokens/anthropic")

    assert resposta.status_code == 404


async def test_delete_nao_valida_nada_no_provedor(cliente: AsyncClient, servidor: Servidor) -> None:
    await cliente.put("/tokens/openai", json={"token": TOKEN})
    chamadas = len(servidor.requisicoes)

    await cliente.delete("/tokens/openai")

    assert len(servidor.requisicoes) == chamadas


# ------------------------------------------------------------------ entrada inválida
async def test_provedor_desconhecido_nem_chega_ao_validador(
    cliente: AsyncClient, servidor: Servidor
) -> None:
    resposta = await cliente.put("/tokens/inexistente", json={"token": TOKEN})

    assert resposta.status_code == 422
    assert servidor.requisicoes == []
