"""Rotas /materiais (RF05): aceite em 202, processamento em segundo plano e listagem.

O pipeline de RAG em si é dublê aqui (ele tem seus próprios testes em
``test_rag_retriever.py``); o que se verifica é o contrato HTTP: o request não
espera o crawler, a mesma URL pode ser reenviada e a listagem mostra uma linha
por URL, não por chunk.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from app.api import materials
from app.auth.deps import get_current_user
from app.db import Base, MaterialContexto, StatusMaterial, Usuario, get_session

URL = "https://exemplo.com/artigo"


@pytest.fixture
async def fabrica():  # noqa: ANN201 - fábrica de sessões do SQLite em memória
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


@pytest.fixture
async def cliente(fabrica, monkeypatch):  # noqa: ANN001, ANN201
    """Cliente HTTP do router de materiais, autenticado como ``u-1``.

    O processamento em segundo plano é substituído por um gravador — o
    ``AsyncClient`` sobre ASGI executa as *background tasks* de verdade e o
    pipeline real tocaria a rede.
    """
    chamadas: list[tuple[str, str]] = []

    async def _gravar(usuario_id: str, url: str) -> None:
        chamadas.append((usuario_id, url))

    monkeypatch.setattr(materials, "processar_material", _gravar)

    async def _sessao():  # noqa: ANN202
        async with fabrica() as sessao:
            yield sessao

    async with fabrica() as sessao:
        usuario = await sessao.get(Usuario, "u-1")

    app = FastAPI()
    app.include_router(materials.router)
    app.dependency_overrides[get_session] = _sessao
    app.dependency_overrides[get_current_user] = lambda: usuario

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://teste") as http:
        http.chamadas = chamadas  # type: ignore[attr-defined]
        yield http


async def semear(fabrica, usuario_id: str, url: str, chunks: int, status) -> None:  # noqa: ANN001
    async with fabrica() as sessao:
        sessao.add_all(
            [
                MaterialContexto(
                    usuario_id=usuario_id,
                    url_origem=url,
                    titulo="Artigo",
                    chunk_indice=indice,
                    conteudo_extraido=f"trecho {indice}",
                    status=status,
                )
                for indice in range(chunks)
            ]
        )
        await sessao.commit()


async def test_post_responde_202_e_enfileira_o_pipeline(cliente, fabrica) -> None:  # noqa: ANN001
    resposta = await cliente.post("/materiais", json={"url": URL})

    assert resposta.status_code == 202
    corpo = resposta.json()
    assert corpo["url_origem"] == URL
    assert corpo["status"] == "processando"
    # O crawler não roda dentro do request: só depois, em segundo plano.
    assert cliente.chamadas == [("u-1", URL)]

    async with fabrica() as sessao:
        linhas = list((await sessao.execute(select(MaterialContexto))).scalars().all())
    assert len(linhas) == 1
    assert linhas[0].status is StatusMaterial.PROCESSANDO


async def test_reenviar_a_mesma_url_reprocessa_sem_duplicar(cliente, fabrica) -> None:  # noqa: ANN001
    await cliente.post("/materiais", json={"url": URL})
    segunda = await cliente.post("/materiais", json={"url": URL})

    assert segunda.status_code == 202
    async with fabrica() as sessao:
        linhas = list((await sessao.execute(select(MaterialContexto))).scalars().all())
    assert len(linhas) == 1
    assert len(cliente.chamadas) == 2


async def test_post_sobre_material_ja_processado_volta_para_processando(cliente, fabrica) -> None:  # noqa: ANN001
    await semear(fabrica, "u-1", URL, chunks=3, status=StatusMaterial.PROCESSADO)

    resposta = await cliente.post("/materiais", json={"url": URL})

    assert resposta.json()["status"] == "processando"
    async with fabrica() as sessao:
        linhas = list((await sessao.execute(select(MaterialContexto))).scalars().all())
    assert len(linhas) == 1  # os 3 chunks antigos saíram junto com o reprocessamento


async def test_get_lista_uma_linha_por_url_e_nao_por_chunk(cliente, fabrica) -> None:  # noqa: ANN001
    await semear(fabrica, "u-1", URL, chunks=4, status=StatusMaterial.PROCESSADO)
    await semear(fabrica, "u-1", "https://exemplo.com/outro", 1, StatusMaterial.ERRO)

    corpo = (await cliente.get("/materiais")).json()

    assert len(corpo) == 2
    por_url = {item["url_origem"]: item for item in corpo}
    assert por_url[URL]["status"] == "processado"
    assert por_url[URL]["titulo"] == "Artigo"
    assert por_url["https://exemplo.com/outro"]["status"] == "erro"


async def test_get_nao_mostra_material_de_outro_aluno(cliente, fabrica) -> None:  # noqa: ANN001
    await semear(fabrica, "u-2", URL, chunks=2, status=StatusMaterial.PROCESSADO)

    assert (await cliente.get("/materiais")).json() == []


async def test_processar_material_nunca_propaga_excecao(monkeypatch) -> None:  # noqa: ANN001
    """A tarefa em segundo plano não pode derrubar o worker."""

    async def _explode(usuario_id: str, **kwargs: object) -> None:
        raise RuntimeError("provedor fora do ar")

    monkeypatch.setattr(materials, "criar_rag_do_usuario", _explode)

    assert await materials.processar_material("u-1", URL) is None
