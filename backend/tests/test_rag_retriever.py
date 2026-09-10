"""Pipeline de registro e busca vetorial do RAG (SPEC-RF05 T05.4).

Nada aqui toca a rede nem um Postgres: o crawler e o provedor de embeddings são
dublês e o banco é um SQLite em memória.

**Limite conhecido:** o operador de distância de cosseno (``<=>``) é do pgvector
e não existe no SQLite. Então a busca é coberta em três frentes:

1. a consulta montada (``montar_consulta_similares``) é compilada no dialeto
   PostgreSQL e inspecionada — escopo por usuário, status, ordenação e ``LIMIT``;
2. os **filtros** dessa mesma consulta rodam de verdade contra o SQLite, com o
   trecho vetorial removido, provando o isolamento entre alunos com dados reais;
3. o limiar e a conversão distância→similaridade rodam sobre linhas devolvidas
   por uma sessão dublê.

O caminho completo (``<=>`` + índice HNSW) só é exercido pelo teste marcado com
``skipif``, que exige um Postgres com pgvector em ``AILANG_TEST_PG_DSN``.
"""

from __future__ import annotations

import inspect
import os

import pytest
from sqlalchemy import select
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from app.agents.services import RAGService as RAGProtocol
from app.config import get_settings
from app.crypto import TokenCipher
from app.db import (
    Base,
    ConfiguracaoAPI,
    MaterialContexto,
    StatusMaterial,
    Usuario,
)
from app.llm import LLMError, LLMRouter
from app.rag import CrawlerError, PaginaLimpa
from app.rag.retriever import (
    LIMIAR_SIMILARIDADE,
    RAGService,
    chaves_do_usuario,
    criar_rag_do_usuario,
    montar_consulta_similares,
    similaridade_de_distancia,
)

DIMENSOES = 1024  # dimensão do Qwen3-Embedding-0.6B (ADR-005)


# --------------------------------------------------------------------- dublês
def vetor(valor: float) -> list[float]:
    """Vetor com a dimensão exata da coluna ``vector(N)`` (``DIMENSOES``)."""
    return [valor] + [0.0] * (DIMENSOES - 1)


class EmbeddingStub:
    """Provedor de embeddings determinístico; registra as chamadas recebidas."""

    nome = "stub"
    dimensoes = DIMENSOES
    requer_chave = True

    def __init__(self, *, falhar: bool = False) -> None:
        self.chamadas: list[list[str]] = []
        self.tipos: list[str] = []  # "documento" ao indexar, "consulta" ao buscar
        self._falhar = falhar

    async def embed(
        self, textos: list[str], *, api_key: str = "", tipo: str = "documento"
    ) -> list[list[float]]:
        self.chamadas.append(list(textos))
        self.tipos.append(tipo)
        if self._falhar:
            raise LLMError(self.nome, "falha simulada")
        return [vetor(float(len(texto) % 10)) for texto in textos]


def roteador(embedding: EmbeddingStub | None = None, *, com_chave: bool = True) -> LLMRouter:
    """``LLMRouter`` real com provedor de embeddings dublê."""
    return LLMRouter(
        provedores={},
        chaves={"stub": "chave-em-memoria"} if com_chave else {},
        preferencia_rapido=[],
        preferencia_forte=[],
        embedding=embedding,
    )


def crawler_fixo(pagina: PaginaLimpa):  # noqa: ANN201 - dublê simples
    async def _fetch(url: str) -> PaginaLimpa:
        return pagina

    return _fetch


def crawler_quebrado(mensagem: str = "HTTP 404"):  # noqa: ANN201 - dublê simples
    async def _fetch(url: str) -> PaginaLimpa:
        raise CrawlerError(mensagem)

    return _fetch


def pagina(url: str = "https://exemplo.com/artigo", palavras: int = 1700) -> PaginaLimpa:
    """Página limpa com ``palavras`` tokens — 1700 rendem 3 chunks no default."""
    return PaginaLimpa(url=url, titulo="Artigo", texto=" ".join(f"w{i}" for i in range(palavras)))


class ResultadoFalso:
    def __init__(self, linhas: list[tuple[str, float]]) -> None:
        self._linhas = linhas

    def all(self) -> list[tuple[str, float]]:
        return list(self._linhas)


class SessaoEspia:
    """Sessão dublê: guarda o statement executado e devolve linhas prontas."""

    def __init__(
        self, linhas: list[tuple[str, float]] | None = None, *, erro: Exception | None = None
    ) -> None:
        self.linhas = linhas or []
        self.statements: list[object] = []
        self._erro = erro

    def __call__(self) -> SessaoEspia:
        return self

    async def __aenter__(self) -> SessaoEspia:
        return self

    async def __aexit__(self, *exc: object) -> bool:
        return False

    async def execute(self, statement: object) -> ResultadoFalso:
        self.statements.append(statement)
        if self._erro is not None:
            raise self._erro
        return ResultadoFalso(self.linhas)

    def sql(self) -> str:
        """SQL do último statement, compilado no dialeto do PostgreSQL."""
        return str(self.statements[-1].compile(dialect=postgresql.dialect()))  # type: ignore[attr-defined]

    def parametros(self) -> dict[str, object]:
        return dict(self.statements[-1].compile(dialect=postgresql.dialect()).params)  # type: ignore[attr-defined]


# -------------------------------------------------------------------- fixtures
@pytest.fixture
async def fabrica():  # noqa: ANN201 - fábrica de sessões do SQLite em memória
    """SQLite em memória com o esquema criado e dois alunos cadastrados."""
    engine = create_async_engine(
        "sqlite+aiosqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sessoes = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    async with sessoes() as sessao:
        sessao.add_all(
            [
                Usuario(
                    id="u-1",
                    nome="Aluno Um",
                    telefone_whatsapp="+5567900000001",
                    email="um@exemplo.com",
                    senha_hash="x",
                ),
                Usuario(
                    id="u-2",
                    nome="Aluno Dois",
                    telefone_whatsapp="+5567900000002",
                    email="dois@exemplo.com",
                    senha_hash="x",
                ),
            ]
        )
        await sessao.commit()
    yield sessoes
    await engine.dispose()


async def materiais(sessoes, usuario_id: str) -> list[MaterialContexto]:  # noqa: ANN001
    """Materiais do aluno, em ordem de chunk."""
    async with sessoes() as sessao:
        stmt = (
            select(MaterialContexto)
            .where(MaterialContexto.usuario_id == usuario_id)
            .order_by(MaterialContexto.url_origem, MaterialContexto.chunk_indice)
        )
        return list((await sessao.execute(stmt)).scalars().all())


# ------------------------------------------------------- conversão e contrato
def test_similaridade_e_o_complemento_da_distancia() -> None:
    assert similaridade_de_distancia(0.0) == 1.0  # vetores idênticos
    assert similaridade_de_distancia(0.25) == 0.75  # complemento exato
    assert similaridade_de_distancia(1.0) == 0.0  # ortogonais
    assert similaridade_de_distancia(2.0) == -1.0  # opostos


def test_assinatura_bate_com_o_protocolo_dos_nos() -> None:
    """Os nós do grafo dependem da assinatura exata do protocolo."""
    for metodo in ("registrar_url", "buscar"):
        assert inspect.signature(getattr(RAGService, metodo)) == inspect.signature(
            getattr(RAGProtocol, metodo)
        )


# --------------------------------------------------------- pipeline (registro)
async def test_pipeline_grava_um_chunk_por_linha(fabrica) -> None:  # noqa: ANN001
    embedding = EmbeddingStub()
    servico = RAGService(roteador(embedding), fabrica, crawler=crawler_fixo(pagina()))

    material_id = await servico.registrar_url("u-1", "https://exemplo.com/artigo")

    linhas = await materiais(fabrica, "u-1")
    assert len(linhas) == 3
    assert [linha.chunk_indice for linha in linhas] == [0, 1, 2]
    assert all(linha.status is StatusMaterial.PROCESSADO for linha in linhas)
    assert all(linha.titulo == "Artigo" for linha in linhas)
    assert all(linha.url_origem == "https://exemplo.com/artigo" for linha in linhas)
    assert all(len(linha.vetor_embedding) == DIMENSOES for linha in linhas)
    assert material_id == linhas[0].id
    # Um embedding por chunk, em uma única chamada ao provedor.
    assert len(embedding.chamadas) == 1
    assert len(embedding.chamadas[0]) == 3


async def test_crawler_error_vira_status_erro(fabrica) -> None:  # noqa: ANN001
    servico = RAGService(roteador(EmbeddingStub()), fabrica, crawler=crawler_quebrado())

    material_id = await servico.registrar_url("u-1", "https://exemplo.com/404")

    linhas = await materiais(fabrica, "u-1")
    assert len(linhas) == 1
    assert linhas[0].status is StatusMaterial.ERRO
    assert linhas[0].conteudo_extraido == ""
    assert material_id == linhas[0].id


async def test_pagina_sem_texto_util_nao_grava_lixo(fabrica) -> None:  # noqa: ANN001
    vazia = PaginaLimpa(url="https://exemplo.com/vazio", titulo="", texto="   \n  ")
    servico = RAGService(roteador(EmbeddingStub()), fabrica, crawler=crawler_fixo(vazia))

    await servico.registrar_url("u-1", "https://exemplo.com/vazio")

    linhas = await materiais(fabrica, "u-1")
    assert [linha.status for linha in linhas] == [StatusMaterial.ERRO]
    assert linhas[0].vetor_embedding is None


async def test_falha_de_embedding_vira_status_erro(fabrica) -> None:  # noqa: ANN001
    servico = RAGService(
        roteador(EmbeddingStub(falhar=True)), fabrica, crawler=crawler_fixo(pagina())
    )

    await servico.registrar_url("u-1", "https://exemplo.com/artigo")

    linhas = await materiais(fabrica, "u-1")
    assert [linha.status for linha in linhas] == [StatusMaterial.ERRO]


async def test_sem_provedor_de_embeddings_vira_status_erro(fabrica) -> None:  # noqa: ANN001
    servico = RAGService(roteador(None), fabrica, crawler=crawler_fixo(pagina()))

    await servico.registrar_url("u-1", "https://exemplo.com/artigo")

    linhas = await materiais(fabrica, "u-1")
    assert [linha.status for linha in linhas] == [StatusMaterial.ERRO]


async def test_reprocessar_mesma_url_substitui_os_chunks(fabrica) -> None:  # noqa: ANN001
    url = "https://exemplo.com/artigo"
    servico = RAGService(roteador(EmbeddingStub()), fabrica, crawler=crawler_fixo(pagina()))
    await servico.registrar_url("u-1", url)
    assert len(await materiais(fabrica, "u-1")) == 3

    # Segunda passada: página menor (1 chunk). Sem violar a UniqueConstraint.
    menor = PaginaLimpa(url=url, titulo="Artigo revisado", texto="texto novo e curto")
    servico_novo = RAGService(roteador(EmbeddingStub()), fabrica, crawler=crawler_fixo(menor))
    await servico_novo.registrar_url("u-1", url)

    linhas = await materiais(fabrica, "u-1")
    assert len(linhas) == 1
    assert linhas[0].conteudo_extraido == "texto novo e curto"
    assert linhas[0].titulo == "Artigo revisado"
    assert linhas[0].status is StatusMaterial.PROCESSADO


async def test_reprocessar_substitui_placeholder_e_erro_anterior(fabrica) -> None:  # noqa: ANN001
    """A API grava um placeholder ``processando``; o pipeline o substitui."""
    url = "https://exemplo.com/artigo"
    async with fabrica() as sessao:
        sessao.add(
            MaterialContexto(
                usuario_id="u-1",
                url_origem=url,
                chunk_indice=0,
                conteudo_extraido="",
                status=StatusMaterial.PROCESSANDO,
            )
        )
        await sessao.commit()

    servico = RAGService(roteador(EmbeddingStub()), fabrica, crawler=crawler_fixo(pagina()))
    await servico.registrar_url("u-1", url)

    linhas = await materiais(fabrica, "u-1")
    assert len(linhas) == 3
    assert all(linha.status is StatusMaterial.PROCESSADO for linha in linhas)


async def test_registro_nao_apaga_material_de_outro_aluno(fabrica) -> None:  # noqa: ANN001
    url = "https://exemplo.com/artigo"
    servico = RAGService(roteador(EmbeddingStub()), fabrica, crawler=crawler_fixo(pagina()))
    await servico.registrar_url("u-2", url)
    await servico.registrar_url("u-1", url)
    await servico.registrar_url("u-1", url)  # reprocessamento do u-1

    assert len(await materiais(fabrica, "u-2")) == 3
    assert len(await materiais(fabrica, "u-1")) == 3


# ------------------------------------------------------------ consulta vetorial
def test_consulta_filtra_usuario_status_e_limita_k() -> None:
    """A consulta compilada tem escopo, filtro de status, ordem e LIMIT."""
    stmt = montar_consulta_similares("u-1", vetor(0.5), 4)
    compilado = stmt.compile(dialect=postgresql.dialect())
    sql = str(compilado)

    assert "materiais_contexto.usuario_id = " in sql
    assert "materiais_contexto.status = " in sql
    assert "vetor_embedding IS NOT NULL" in sql
    assert "<=>" in sql  # distância de cosseno do pgvector
    assert "ORDER BY" in sql and "ASC" in sql  # menor distância primeiro
    assert "LIMIT" in sql
    assert "u-1" in compilado.params.values()
    assert 4 in compilado.params.values()


async def test_busca_escopa_por_usuario_e_respeita_k() -> None:
    espia = SessaoEspia([("trecho", 0.1)])
    servico = RAGService(roteador(EmbeddingStub()), espia)  # type: ignore[arg-type]

    await servico.buscar("u-9", "do you like coffee?", k=2)

    assert "materiais_contexto.usuario_id = " in espia.sql()
    assert "u-9" in espia.parametros().values()
    assert 2 in espia.parametros().values()


async def test_limiar_descarta_trecho_fraco() -> None:
    """O corte é por similaridade, e o banco devolve distância.

    As distâncias saem do próprio ``LIMIAR_SIMILARIDADE`` para o teste continuar
    valendo quando ele for recalibrado (a escala depende do modelo — ADR-005).
    """
    no_limiar = 1 - LIMIAR_SIMILARIDADE  # exatamente no corte: entra
    forte = no_limiar / 2  # mais perto: entra
    fraco = (1 + no_limiar) / 2  # mais longe que o corte: sai
    espia = SessaoEspia([("forte", forte), ("no limiar", no_limiar), ("fraco", fraco)])
    servico = RAGService(roteador(EmbeddingStub()), espia)  # type: ignore[arg-type]

    assert await servico.buscar("u-1", "consulta") == ["forte", "no limiar"]


async def test_busca_sem_provedor_de_embeddings_devolve_vazio() -> None:
    espia = SessaoEspia([("nunca chega aqui", 0.0)])
    servico = RAGService(roteador(None), espia)  # type: ignore[arg-type]

    assert await servico.buscar("u-1", "consulta") == []
    assert espia.statements == []


async def test_busca_sem_chave_do_aluno_devolve_vazio() -> None:
    espia = SessaoEspia([("nunca chega aqui", 0.0)])
    servico = RAGService(roteador(EmbeddingStub(), com_chave=False), espia)  # type: ignore[arg-type]

    assert await servico.buscar("u-1", "consulta") == []


async def test_busca_com_provedor_falhando_devolve_vazio() -> None:
    servico = RAGService(roteador(EmbeddingStub(falhar=True)), SessaoEspia())  # type: ignore[arg-type]

    assert await servico.buscar("u-1", "consulta") == []


async def test_busca_com_consulta_vazia_nao_chama_o_provedor() -> None:
    embedding = EmbeddingStub()
    servico = RAGService(roteador(embedding), SessaoEspia())  # type: ignore[arg-type]

    assert await servico.buscar("u-1", "   ") == []
    assert await servico.buscar("u-1", "consulta", k=0) == []
    assert embedding.chamadas == []


async def test_busca_com_banco_indisponivel_devolve_vazio() -> None:
    espia = SessaoEspia(erro=OperationalError("select", {}, Exception("sem banco")))
    servico = RAGService(roteador(EmbeddingStub()), espia)  # type: ignore[arg-type]

    assert await servico.buscar("u-1", "consulta") == []


async def test_filtros_da_busca_isolam_alunos_no_banco(fabrica) -> None:  # noqa: ANN001
    """Isolamento com dados reais: o SQLite executa a consulta sem o ``<=>``.

    Só a parte vetorial (colunas de distância e ``ORDER BY``) é removida; o
    ``WHERE`` e o ``LIMIT`` são exatamente os que vão para o Postgres.
    """
    async with fabrica() as sessao:
        sessao.add_all(
            [
                MaterialContexto(
                    usuario_id="u-1",
                    url_origem="https://exemplo.com/a",
                    chunk_indice=0,
                    conteudo_extraido="trecho do aluno um",
                    status=StatusMaterial.PROCESSADO,
                    vetor_embedding=vetor(0.1),
                ),
                MaterialContexto(
                    usuario_id="u-1",
                    url_origem="https://exemplo.com/a",
                    chunk_indice=1,
                    conteudo_extraido="ainda processando",
                    status=StatusMaterial.PROCESSANDO,
                    vetor_embedding=vetor(0.2),
                ),
                MaterialContexto(
                    usuario_id="u-1",
                    url_origem="https://exemplo.com/b",
                    chunk_indice=0,
                    conteudo_extraido="sem vetor",
                    status=StatusMaterial.PROCESSADO,
                ),
                MaterialContexto(
                    usuario_id="u-2",
                    url_origem="https://exemplo.com/a",
                    chunk_indice=0,
                    conteudo_extraido="segredo do aluno dois",
                    status=StatusMaterial.PROCESSADO,
                    vetor_embedding=vetor(0.1),
                ),
            ]
        )
        await sessao.commit()

    stmt = montar_consulta_similares("u-1", vetor(0.1), 4)
    sem_vetor = stmt.with_only_columns(MaterialContexto.conteudo_extraido).order_by(None)
    async with fabrica() as sessao:
        encontrados = list((await sessao.execute(sem_vetor)).scalars().all())

    assert encontrados == ["trecho do aluno um"]
    assert "segredo do aluno dois" not in encontrados


# --------------------------------------------- montagem do serviço do usuário
async def test_chaves_do_usuario_decifra_e_ignora_token_ilegivel(fabrica) -> None:  # noqa: ANN001
    cipher = TokenCipher(get_settings().master_key)
    async with fabrica() as sessao:
        sessao.add(
            ConfiguracaoAPI(
                usuario_id="u-1",
                token_openai_criptografado=cipher.encrypt("chave-do-aluno", "u-1"),
                token_anthropic_criptografado="isto-nao-e-um-ciphertext",
            )
        )
        await sessao.commit()

    async with fabrica() as sessao:
        chaves = await chaves_do_usuario(sessao, "u-1")

    assert chaves == {"openai": "chave-do-aluno"}


async def test_criar_rag_do_usuario_sem_chaves_nao_quebra(fabrica) -> None:  # noqa: ANN001
    """Caminho usado pela tarefa de segundo plano da API."""
    servico = await criar_rag_do_usuario("u-1", sessao_factory=fabrica)

    assert isinstance(servico, RAGService)
    # Aluno sem chave cadastrada: busca vazia, sem exceção.
    assert await servico.buscar("u-1", "consulta") == []


# ------------------------------------------------------- integração (Postgres)
DSN_PG = os.getenv("AILANG_TEST_PG_DSN", "")


@pytest.mark.skipif(
    not DSN_PG,
    reason="Requer Postgres com pgvector: defina AILANG_TEST_PG_DSN "
    "(ex.: postgresql+asyncpg://ailang:ailang@localhost:5432/ailang_test).",
)
async def test_busca_vetorial_ponta_a_ponta_no_postgres() -> None:
    """Único teste que exercita o operador ``<=>`` de verdade."""
    from sqlalchemy import text

    engine = create_async_engine(DSN_PG)
    sessoes = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
            await conn.run_sync(Base.metadata.drop_all)
            await conn.run_sync(Base.metadata.create_all)
        async with sessoes() as sessao:
            sessao.add_all(
                [
                    Usuario(
                        id="pg-1",
                        nome="Um",
                        telefone_whatsapp="+5567911111111",
                        email="pg1@exemplo.com",
                        senha_hash="x",
                    ),
                    Usuario(
                        id="pg-2",
                        nome="Dois",
                        telefone_whatsapp="+5567922222222",
                        email="pg2@exemplo.com",
                        senha_hash="x",
                    ),
                ]
            )
            await sessao.commit()

        alvo = vetor(1.0)
        distante = [0.0, 1.0] + [0.0] * (DIMENSOES - 2)
        async with sessoes() as sessao:
            sessao.add_all(
                [
                    MaterialContexto(
                        usuario_id="pg-1",
                        url_origem="https://exemplo.com/a",
                        chunk_indice=0,
                        conteudo_extraido="trecho relevante",
                        status=StatusMaterial.PROCESSADO,
                        vetor_embedding=alvo,
                    ),
                    MaterialContexto(
                        usuario_id="pg-1",
                        url_origem="https://exemplo.com/a",
                        chunk_indice=1,
                        conteudo_extraido="trecho ortogonal",
                        status=StatusMaterial.PROCESSADO,
                        vetor_embedding=distante,
                    ),
                    MaterialContexto(
                        usuario_id="pg-2",
                        url_origem="https://exemplo.com/a",
                        chunk_indice=0,
                        conteudo_extraido="segredo do outro aluno",
                        status=StatusMaterial.PROCESSADO,
                        vetor_embedding=alvo,
                    ),
                ]
            )
            await sessao.commit()

        class EmbeddingFixo(EmbeddingStub):
            # Herda `nome = "stub"`: é o provedor para o qual `roteador()` cadastra
            # a chave. Um nome diferente faria o router levantar
            # SemProvedorDisponivel, e `buscar` devolveria [] sem nunca consultar
            # o banco — o teste passaria a medir o nada.
            dimensoes = DIMENSOES
            requer_chave = True

            async def embed(
                self, textos: list[str], *, api_key: str = "", tipo: str = "documento"
            ) -> list[list[float]]:
                return [alvo for _ in textos]

        servico = RAGService(roteador(EmbeddingFixo()), sessoes)
        trechos = await servico.buscar("pg-1", "consulta")

        # O ortogonal (similaridade 0) fica abaixo do limiar; o do outro aluno,
        # apesar de idêntico ao alvo, está fora do escopo.
        assert trechos == ["trecho relevante"]
    finally:
        await engine.dispose()
