"""Durabilidade da indexação de materiais e aviso ao aluno (SPEC-RF05 §5).

Duas garantias, testadas aqui de ponta a ponta com SQLite em memória e dublês
para crawler, embeddings e canal de mensagens — **nenhum teste toca a rede**:

1. **A indexação sobrevive a uma queda.** O placeholder ``processando`` é
   gravado e commitado antes do crawler; se o processo morre no meio, ele fica
   no banco e o job ``retomar_materiais_travados`` refaz o trabalho. O
   reprocessamento reescreve as linhas da URL num só DELETE+INSERT, então a
   ``UniqueConstraint(usuario_id, url_origem, chunk_indice)`` continua valendo.
2. **O aluno fica sabendo.** Toda URL que termina em ``erro`` gera um aviso em
   português com o motivo real, entregue por um canal injetado — e só uma vez.

O relógio é sempre fixo (``AGORA``) e o ``criado_em`` das linhas é acertado à
mão: as janelas de retomada e desistência são medidas em minutos e horas, e
depender do relógio da máquina deixaria a suíte instável.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api.materials import _titulo_visivel
from app.db import Base, MaterialContexto, StatusMaterial, Usuario
from app.rag import (
    ConteudoNaoHTML,
    CrawlerError,
    PaginaGrandeDemais,
    PaginaInacessivel,
    PaginaLimpa,
    RobotsBloqueado,
)
from app.rag.retriever import (
    MOTIVO_EMBEDDING,
    MOTIVO_GRANDE_DEMAIS,
    MOTIVO_INACESSIVEL,
    MOTIVO_NAO_HTML,
    MOTIVO_ROBOTS,
    MOTIVO_SEM_TEXTO,
    MOTIVO_TEMPO_ESGOTADO,
    RAGService,
    rotulo_erro,
    rotulo_processando,
)
from app.scheduler.jobs import (
    PRAZO_DESISTENCIA_MATERIAL,
    PRAZO_RETOMADA_MATERIAL,
    AvisoMaterial,
    DependenciasMaterial,
    _trocar_rotulo,
    avisar_materiais_com_erro,
    retomar_materiais_travados,
)
from tests.test_rag_retriever import EmbeddingStub, crawler_fixo, pagina, roteador

AGORA = datetime(2026, 9, 10, 15, 0, tzinfo=timezone.utc)
URL = "https://exemplo.com/artigo"


# --------------------------------------------------------------------- dublês
def crawler_que_levanta(exc: Exception):  # noqa: ANN201 - dublê simples
    """Crawler que sempre falha com a exceção dada."""

    async def _fetch(url: str) -> PaginaLimpa:
        raise exc

    return _fetch


def crawler_que_morre():  # noqa: ANN201 - dublê simples
    """Simula a queda do processo: exceção que o pipeline **não** trata.

    ``RAGService`` converte ``CrawlerError``/``LLMError`` em ``status='erro'``.
    Um ``RuntimeError`` atravessa tudo, exatamente como um OOM ou um SIGKILL no
    meio do crawler deixaria o material: sem resultado e sem linha de erro.
    """

    async def _fetch(url: str) -> PaginaLimpa:
        raise RuntimeError("o worker morreu no meio do crawler")

    return _fetch


def crawler_espiao(fabrica, visto: list[MaterialContexto]):  # noqa: ANN001, ANN201
    """Crawler que, enquanto "trabalha", lê o banco por outra sessão.

    É a prova de que o placeholder já está **commitado** durante o trabalho
    pesado, e não apenas pendente na sessão de quem o gravou.
    """

    async def _fetch(url: str) -> PaginaLimpa:
        await asyncio.sleep(0)  # cede o loop: nada aqui depende de ordem de escalonamento
        visto.extend(await materiais(fabrica, "u-1"))
        return pagina(url)

    return _fetch


class RagInerte:
    """Retomada que não conclui nada: o material segue preso em ``processando``.

    Serve para observar várias passadas do job sobre o mesmo material sem que
    ele saia do estado — é assim que se enxerga o contador de tentativas subir.
    """

    def __init__(self) -> None:
        self.chamadas: list[tuple[str, str]] = []

    async def reprocessar_url(self, usuario_id: str, url: str) -> str:
        self.chamadas.append((usuario_id, url))
        return ""


class RagQueFalha:
    def __init__(self) -> None:
        self.chamadas: list[tuple[str, str]] = []

    async def reprocessar_url(self, usuario_id: str, url: str) -> str:
        self.chamadas.append((usuario_id, url))
        raise RuntimeError("provedor de embeddings fora do ar")


class AvisoFalso:
    """Canal de mensagens dublê; pode falhar em URLs escolhidas."""

    def __init__(self, falhar_em: set[str] | None = None) -> None:
        self.enviados: list[AvisoMaterial] = []
        self._falhar_em = falhar_em or set()

    async def __call__(self, aviso: AvisoMaterial) -> None:
        if aviso.url in self._falhar_em:
            raise RuntimeError("a Meta devolveu HTTP 500")
        self.enviados.append(aviso)


def fabrica_rag(servico: object):  # noqa: ANN201 - dublê simples
    """Fábrica injetável de ``RAGService`` por aluno (o que o job espera)."""
    chamadas: list[str] = []

    async def _criar(usuario_id: str):  # noqa: ANN202
        chamadas.append(usuario_id)
        return servico

    _criar.chamadas = chamadas  # type: ignore[attr-defined]
    return _criar


def deps_material(rag: object = None, avisar: AvisoFalso | None = None) -> DependenciasMaterial:
    return DependenciasMaterial(
        rag=fabrica_rag(rag if rag is not None else RagInerte()),  # type: ignore[arg-type]
        avisar=avisar,
        agora=lambda: AGORA,
    )


# ------------------------------------------------------------------- fixtures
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


@pytest.fixture
async def sessao(fabrica):  # noqa: ANN001, ANN201 - sessão que os jobs recebem
    async with fabrica() as s:
        yield s


# -------------------------------------------------------------------- helpers
async def materiais(fabrica, usuario_id: str = "u-1") -> list[MaterialContexto]:  # noqa: ANN001
    """Materiais do aluno, em ordem de URL e chunk."""
    async with fabrica() as s:
        stmt = (
            select(MaterialContexto)
            .where(MaterialContexto.usuario_id == usuario_id)
            .order_by(MaterialContexto.url_origem, MaterialContexto.chunk_indice)
        )
        return list((await s.execute(stmt)).scalars().all())


async def envelhecer(fabrica, url: str, idade: timedelta) -> None:  # noqa: ANN001
    """Recua o ``criado_em`` das linhas da URL — o relógio que os jobs consultam."""
    async with fabrica() as s:
        await s.execute(
            update(MaterialContexto)
            .where(MaterialContexto.url_origem == url)
            .values(criado_em=AGORA - idade)
        )
        await s.commit()


async def semear_erro(fabrica, url: str, motivo: str, usuario_id: str = "u-1") -> str:
    """Cria direto uma linha ``erro`` com aviso pendente."""
    async with fabrica() as s:
        linha = MaterialContexto(
            usuario_id=usuario_id,
            url_origem=url,
            titulo=rotulo_erro(motivo),
            chunk_indice=0,
            conteudo_extraido="",
            status=StatusMaterial.ERRO,
            criado_em=AGORA - timedelta(minutes=1),
        )
        s.add(linha)
        await s.flush()
        material_id = linha.id
        await s.commit()
    return material_id


def servico(fabrica, *, crawler, embedding: EmbeddingStub | None = None) -> RAGService:  # noqa: ANN001
    return RAGService(
        roteador(embedding if embedding is not None else EmbeddingStub()), fabrica, crawler=crawler
    )


# ============================================================== 1. durabilidade
async def test_placeholder_ja_esta_no_banco_durante_o_trabalho_pesado(fabrica) -> None:  # noqa: ANN001
    """O rastro existe *enquanto* o crawler roda, não só depois dele."""
    visto: list[MaterialContexto] = []

    await servico(fabrica, crawler=crawler_espiao(fabrica, visto)).registrar_url("u-1", URL)

    assert len(visto) == 1, "o placeholder precisa estar commitado antes do crawler"
    assert visto[0].status is StatusMaterial.PROCESSANDO
    assert visto[0].url_origem == URL
    assert visto[0].titulo == rotulo_processando()
    # E, terminado o pipeline, o placeholder deu lugar aos chunks de verdade.
    assert [linha.status for linha in await materiais(fabrica)] == [StatusMaterial.PROCESSADO] * 3


async def test_queda_no_meio_deixa_o_material_recuperavel(fabrica) -> None:  # noqa: ANN001
    """Sem o placeholder, uma queda apagaria o material da existência."""
    with pytest.raises(RuntimeError):
        await servico(fabrica, crawler=crawler_que_morre()).registrar_url("u-1", URL)

    linhas = await materiais(fabrica)
    assert [linha.status for linha in linhas] == [StatusMaterial.PROCESSANDO]
    assert linhas[0].titulo == rotulo_processando()


async def test_job_reprocessa_material_travado_ate_processado(fabrica, sessao) -> None:  # noqa: ANN001
    """A queda vira material completo depois de uma passada do job."""
    with pytest.raises(RuntimeError):
        await servico(fabrica, crawler=crawler_que_morre()).registrar_url("u-1", URL)
    await envelhecer(fabrica, URL, PRAZO_RETOMADA_MATERIAL + timedelta(minutes=1))

    saudavel = servico(fabrica, crawler=crawler_fixo(pagina(URL)))
    resultado = await retomar_materiais_travados(sessao, deps=deps_material(rag=saudavel))

    assert resultado.reprocessados == 1
    assert resultado.desistidos == 0
    linhas = await materiais(fabrica)
    assert len(linhas) == 3
    assert all(linha.status is StatusMaterial.PROCESSADO for linha in linhas)
    assert [linha.chunk_indice for linha in linhas] == [0, 1, 2]
    assert all(linha.titulo == "Artigo" for linha in linhas)


async def test_retomada_repetida_nao_duplica_chunks(fabrica, sessao) -> None:  # noqa: ANN001
    """Reprocessar respeita a ``UniqueConstraint`` porque substitui, não soma."""
    with pytest.raises(RuntimeError):
        await servico(fabrica, crawler=crawler_que_morre()).registrar_url("u-1", URL)
    await envelhecer(fabrica, URL, PRAZO_RETOMADA_MATERIAL + timedelta(minutes=1))

    saudavel = servico(fabrica, crawler=crawler_fixo(pagina(URL)))
    await retomar_materiais_travados(sessao, deps=deps_material(rag=saudavel))
    # Duas retomadas a mais, direto no serviço: é o que aconteceria se duas
    # réplicas do scheduler pegassem o mesmo material antes da reserva valer.
    await saudavel.reprocessar_url("u-1", URL)
    await saudavel.reprocessar_url("u-1", URL)

    linhas = await materiais(fabrica)
    assert len(linhas) == 3
    assert [linha.chunk_indice for linha in linhas] == [0, 1, 2]
    assert all(linha.status is StatusMaterial.PROCESSADO for linha in linhas)


async def test_material_recem_recebido_nao_e_retomado(fabrica, sessao) -> None:  # noqa: ANN001
    """Dentro do prazo normal, a indexação ainda pode estar rodando."""
    with pytest.raises(RuntimeError):
        await servico(fabrica, crawler=crawler_que_morre()).registrar_url("u-1", URL)
    await envelhecer(fabrica, URL, PRAZO_RETOMADA_MATERIAL - timedelta(minutes=1))

    inerte = RagInerte()
    resultado = await retomar_materiais_travados(sessao, deps=deps_material(rag=inerte))

    assert resultado == type(resultado)(reprocessados=0, desistidos=0)
    assert inerte.chamadas == []
    linhas = await materiais(fabrica)
    assert [linha.status for linha in linhas] == [StatusMaterial.PROCESSANDO]
    assert linhas[0].titulo == rotulo_processando(), "sem reserva, o contador não anda"


async def test_retomada_conta_as_tentativas_no_rotulo(fabrica, sessao) -> None:  # noqa: ANN001
    """Cada reserva muda o rótulo — é isso que faz o UPDATE condicional funcionar."""
    with pytest.raises(RuntimeError):
        await servico(fabrica, crawler=crawler_que_morre()).registrar_url("u-1", URL)
    await envelhecer(fabrica, URL, PRAZO_RETOMADA_MATERIAL + timedelta(minutes=1))

    inerte = RagInerte()
    deps = deps_material(rag=inerte)
    await retomar_materiais_travados(sessao, deps=deps)
    assert (await materiais(fabrica))[0].titulo == rotulo_processando(1)

    await retomar_materiais_travados(sessao, deps=deps)
    assert (await materiais(fabrica))[0].titulo == rotulo_processando(2)
    assert len(inerte.chamadas) == 2


async def test_reserva_com_rotulo_desatualizado_nao_leva(fabrica, sessao) -> None:  # noqa: ANN001
    """Quem leu o rótulo antigo perde a disputa: ``rowcount == 0``, sem exceção."""
    with pytest.raises(RuntimeError):
        await servico(fabrica, crawler=crawler_que_morre()).registrar_url("u-1", URL)
    material_id = (await materiais(fabrica))[0].id

    levou = await _trocar_rotulo(
        sessao,
        material_id,
        de=rotulo_processando(),
        para=rotulo_processando(1),
        status=StatusMaterial.PROCESSANDO,
    )
    perdeu = await _trocar_rotulo(
        sessao,
        material_id,
        de=rotulo_processando(),  # valor que a outra réplica tinha lido
        para=rotulo_processando(1),
        status=StatusMaterial.PROCESSANDO,
    )

    assert levou is True
    assert perdeu is False


async def test_falha_de_um_material_nao_derruba_o_lote(fabrica, sessao) -> None:  # noqa: ANN001
    outra = "https://exemplo.com/outro"
    for alvo in (URL, outra):
        with pytest.raises(RuntimeError):
            await servico(fabrica, crawler=crawler_que_morre()).registrar_url("u-1", alvo)
    await envelhecer(fabrica, URL, PRAZO_RETOMADA_MATERIAL + timedelta(minutes=2))
    await envelhecer(fabrica, outra, PRAZO_RETOMADA_MATERIAL + timedelta(minutes=1))

    # O mais antigo vem primeiro na fila e explode; o segundo tem de ser atendido.
    quebrado = RagQueFalha()
    saudavel = servico(fabrica, crawler=crawler_fixo(pagina(outra)))

    async def _criar(usuario_id: str):  # noqa: ANN202
        return quebrado if not quebrado.chamadas else saudavel

    resultado = await retomar_materiais_travados(
        sessao,
        deps=DependenciasMaterial(rag=_criar, avisar=None, agora=lambda: AGORA),  # type: ignore[arg-type]
    )

    assert resultado.reprocessados == 1
    por_url = {linha.url_origem: linha.status for linha in await materiais(fabrica)}
    assert por_url[outra] is StatusMaterial.PROCESSADO
    assert por_url[URL] is StatusMaterial.PROCESSANDO  # volta na próxima passada


# ============================================================== 2. desistência
async def test_material_perdido_para_de_ser_tentado(fabrica, sessao) -> None:  # noqa: ANN001
    """Passado o teto, o material vira ``erro`` e sai da fila de retomada."""
    with pytest.raises(RuntimeError):
        await servico(fabrica, crawler=crawler_que_morre()).registrar_url("u-1", URL)
    await envelhecer(fabrica, URL, PRAZO_DESISTENCIA_MATERIAL + timedelta(minutes=1))

    inerte = RagInerte()
    primeira = await retomar_materiais_travados(sessao, deps=deps_material(rag=inerte))

    assert primeira.desistidos == 1
    assert primeira.reprocessados == 0
    assert inerte.chamadas == [], "material perdido não gasta mais crawler"
    linhas = await materiais(fabrica)
    assert [linha.status for linha in linhas] == [StatusMaterial.ERRO]
    assert linhas[0].titulo == rotulo_erro(MOTIVO_TEMPO_ESGOTADO)

    # E não volta: a passada seguinte não encontra mais nada para fazer.
    segunda = await retomar_materiais_travados(sessao, deps=deps_material(rag=inerte))
    assert segunda.desistidos == 0
    assert segunda.reprocessados == 0
    assert inerte.chamadas == []


async def test_desistencia_avisa_o_aluno(fabrica, sessao) -> None:  # noqa: ANN001
    with pytest.raises(RuntimeError):
        await servico(fabrica, crawler=crawler_que_morre()).registrar_url("u-1", URL)
    await envelhecer(fabrica, URL, PRAZO_DESISTENCIA_MATERIAL + timedelta(minutes=1))

    canal = AvisoFalso()
    deps = deps_material(avisar=canal)
    await retomar_materiais_travados(sessao, deps=deps)
    await avisar_materiais_com_erro(sessao, deps=deps)

    assert len(canal.enviados) == 1
    assert canal.enviados[0].motivo == MOTIVO_TEMPO_ESGOTADO
    assert "Tentei várias vezes" in canal.enviados[0].texto


# ==================================================================== 3. avisos
CASOS_DE_FALHA = [
    (
        "robots",
        RobotsBloqueado("O site não permite a indexação de X (robots.txt)."),
        MOTIVO_ROBOTS,
        "robots.txt",
    ),
    (
        "nao_html",
        ConteudoNaoHTML("Conteúdo não-HTML (application/pdf)."),
        MOTIVO_NAO_HTML,
        "não abre uma página de texto",
    ),
    (
        "grande",
        PaginaGrandeDemais("Página maior que 2 MB."),
        MOTIVO_GRANDE_DEMAIS,
        "grande demais",
    ),
    (
        "fora_do_ar",
        PaginaInacessivel("HTTP 503 em https://exemplo.com/artigo"),
        MOTIVO_INACESSIVEL,
        "não respondeu",
    ),
]


@pytest.mark.parametrize(
    ("nome", "erro", "motivo", "trecho"), CASOS_DE_FALHA, ids=lambda v: str(v)[:20]
)
async def test_aviso_traz_o_motivo_real_da_falha(  # noqa: ANN001
    fabrica, sessao, nome: str, erro: Exception, motivo: str, trecho: str
) -> None:
    """Cada recusa do crawler vira uma frase diferente — nada de "deu erro"."""
    await servico(fabrica, crawler=crawler_que_levanta(erro)).registrar_url("u-1", URL)

    canal = AvisoFalso()
    enviados = await avisar_materiais_com_erro(sessao, deps=deps_material(avisar=canal))

    assert enviados == 1
    aviso = canal.enviados[0]
    assert aviso.motivo == motivo
    assert aviso.url == URL
    assert aviso.telefone == "+5567900000001"
    assert aviso.usuario_id == "u-1"
    assert trecho in aviso.texto
    assert URL in aviso.texto


async def test_aviso_de_pagina_sem_texto_util(fabrica, sessao) -> None:  # noqa: ANN001
    vazia = PaginaLimpa(url=URL, titulo="", texto="   \n  ")
    await servico(fabrica, crawler=crawler_fixo(vazia)).registrar_url("u-1", URL)

    canal = AvisoFalso()
    await avisar_materiais_com_erro(sessao, deps=deps_material(avisar=canal))

    assert canal.enviados[0].motivo == MOTIVO_SEM_TEXTO
    assert "não achei texto" in canal.enviados[0].texto


async def test_aviso_de_falha_de_embedding_aponta_as_chaves(fabrica, sessao) -> None:  # noqa: ANN001
    """A página abriu; quem falhou foi o provedor — o texto tem de dizer isso."""
    alvo = servico(fabrica, crawler=crawler_fixo(pagina(URL)), embedding=EmbeddingStub(falhar=True))
    await alvo.registrar_url("u-1", URL)

    canal = AvisoFalso()
    await avisar_materiais_com_erro(sessao, deps=deps_material(avisar=canal))

    assert canal.enviados[0].motivo == MOTIVO_EMBEDDING
    assert "chaves de API" in canal.enviados[0].texto


async def test_aviso_nao_se_repete_para_o_mesmo_material(fabrica, sessao) -> None:  # noqa: ANN001
    """O rótulo passa de ``erro:`` para ``avisado:`` e o material sai da fila."""
    await servico(fabrica, crawler=crawler_que_levanta(CrawlerError("HTTP 404"))).registrar_url(
        "u-1", URL
    )

    canal = AvisoFalso()
    deps = deps_material(avisar=canal)
    assert await avisar_materiais_com_erro(sessao, deps=deps) == 1
    assert await avisar_materiais_com_erro(sessao, deps=deps) == 0
    assert await avisar_materiais_com_erro(sessao, deps=deps) == 0

    assert len(canal.enviados) == 1
    assert (await materiais(fabrica))[0].titulo == rotulo_erro(MOTIVO_INACESSIVEL, avisado=True)


async def test_falha_no_envio_nao_derruba_o_job_nem_o_lote(fabrica, sessao) -> None:  # noqa: ANN001
    """Um envio que estoura é registrado; os outros dois saem normalmente."""
    quebrada = "https://exemplo.com/quebrada"
    await semear_erro(fabrica, quebrada, MOTIVO_INACESSIVEL)
    await semear_erro(fabrica, "https://exemplo.com/a", MOTIVO_ROBOTS)
    await semear_erro(fabrica, "https://exemplo.com/b", MOTIVO_NAO_HTML)

    canal = AvisoFalso(falhar_em={quebrada})
    avisados = await avisar_materiais_com_erro(sessao, deps=deps_material(avisar=canal))

    assert avisados == 2
    assert {aviso.url for aviso in canal.enviados} == {
        "https://exemplo.com/a",
        "https://exemplo.com/b",
    }
    # A reserva é anterior ao envio (at-most-once): o aviso que falhou não volta
    # em laço a cada minuto. É a mesma escolha do disparo de sessões.
    por_url = {linha.url_origem: linha.titulo for linha in await materiais(fabrica)}
    assert por_url[quebrada] == rotulo_erro(MOTIVO_INACESSIVEL, avisado=True)
    assert await avisar_materiais_com_erro(sessao, deps=deps_material(avisar=canal)) == 0


async def test_aviso_nao_vaza_material_entre_alunos(fabrica, sessao) -> None:  # noqa: ANN001
    await semear_erro(fabrica, URL, MOTIVO_ROBOTS, usuario_id="u-2")

    canal = AvisoFalso()
    await avisar_materiais_com_erro(sessao, deps=deps_material(avisar=canal))

    assert canal.enviados[0].usuario_id == "u-2"
    assert canal.enviados[0].telefone == "+5567900000002"


async def test_sem_canal_configurado_o_aviso_fica_pendente(fabrica, sessao) -> None:  # noqa: ANN001
    """Sem ``avisar``, o job não faz nada — e não perde o aviso."""
    await semear_erro(fabrica, URL, MOTIVO_ROBOTS)

    assert await avisar_materiais_com_erro(sessao, deps=deps_material()) == 0
    assert (await materiais(fabrica))[0].titulo == rotulo_erro(MOTIVO_ROBOTS)


# ============================================================ 4. dashboard (RF06)
def test_dashboard_traduz_o_rotulo_de_controle() -> None:
    """O rótulo é de máquina; o painel do aluno mostra texto de gente."""
    assert _titulo_visivel("processado", "Artigo") == "Artigo"
    assert _titulo_visivel("processando", rotulo_processando(2)) is None
    assert _titulo_visivel("erro", rotulo_erro(MOTIVO_ROBOTS)) == (
        "O site não permite indexação (robots.txt)."
    )
    assert _titulo_visivel("erro", rotulo_erro(MOTIVO_NAO_HTML, avisado=True)) == (
        "O link não é uma página de texto."
    )
    # Registro anterior a este formato: passa reto, sem virar "desconhecido".
    assert _titulo_visivel("erro", "Artigo antigo") == "Artigo antigo"
