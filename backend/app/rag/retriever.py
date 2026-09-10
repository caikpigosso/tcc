"""Serviço de RAG sobre pgvector (RF05): registro de URLs e busca por similaridade.

Pipeline de registro: ``fetch_clean`` → ``dividir_em_chunks`` → ``LLMRouter.embed``
→ uma linha em ``materiais_contexto`` por chunk, com o vetor de ``EMBEDDING_DIMS`` dimensões
(1024 no modelo local padrão — ADR-005).

Pipeline de busca: embedding da consulta → distância de cosseno (operador ``<=>``
do pgvector) → top-k do próprio aluno acima do limiar de similaridade.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Sequence

from sqlalchemy import Select, delete, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import get_settings
from app.crypto import CryptoError, TokenCipher
from app.db import ConfiguracaoAPI, MaterialContexto, SessionLocal, StatusMaterial
from app.llm import LLMError, LLMRouter, SemProvedorDisponivel
from app.rag.crawler import CrawlerError, PaginaLimpa, fetch_clean
from app.rag.embeddings import dividir_em_chunks

log = logging.getLogger(__name__)

#: Similaridade mínima (0 a 1) para um trecho entrar no contexto — SPEC-RF05 §6.
LIMIAR_SIMILARIDADE = 0.75

#: Quantidade padrão de trechos devolvidos pela busca (SPEC-RF05 §6).
K_PADRAO = 4

#: Assinatura do crawler; injetável para testes não tocarem a rede.
Crawler = Callable[[str], Awaitable[PaginaLimpa]]

FabricaSessao = async_sessionmaker[AsyncSession]


def similaridade_de_distancia(distancia: float) -> float:
    """Converte a **distância** de cosseno do pgvector em **similaridade**.

    O operador ``<=>`` devolve distância, não similaridade: 0 para vetores
    idênticos, 1 para ortogonais e 2 para opostos. O limiar do SPEC-RF05 é de
    similaridade, logo ``similaridade = 1 - distância``. Inverter os dois é o
    erro clássico aqui — daí esta função existir sozinha e ser testada.
    """
    return 1.0 - float(distancia)


def montar_consulta_similares(
    usuario_id: str, vetor: Sequence[float], k: int = K_PADRAO
) -> Select[tuple[str, float]]:
    """Monta o SELECT dos ``k`` chunks mais próximos do ``vetor``, do aluno.

    Três garantias ficam explícitas na consulta: escopo por ``usuario_id``
    (materiais nunca são compartilhados — SPEC-RF05 §8), somente material já
    processado e ordenação ascendente por distância (menor distância = mais
    parecido). O limiar é aplicado depois, sobre a similaridade convertida.
    """
    distancia = MaterialContexto.vetor_embedding.cosine_distance(list(vetor))
    return (
        select(MaterialContexto.conteudo_extraido, distancia.label("distancia"))
        .where(
            MaterialContexto.usuario_id == usuario_id,
            MaterialContexto.status == StatusMaterial.PROCESSADO,
            MaterialContexto.vetor_embedding.is_not(None),
        )
        .order_by(distancia.asc())
        .limit(k)
    )


class RAGService:
    """Registra URLs e busca trechos por similaridade para um usuário.

    Implementa o protocolo ``agents.services.RAGService``: os métodos públicos
    ``registrar_url`` e ``buscar`` mantêm exatamente a assinatura esperada pelos
    nós do grafo. As dependências (banco, crawler, limiar) entram pelo
    construtor para os testes poderem substituí-las.
    """

    def __init__(
        self,
        llm: LLMRouter,
        sessao_factory: FabricaSessao | None = None,
        *,
        crawler: Crawler | None = None,
        limiar: float = LIMIAR_SIMILARIDADE,
    ) -> None:
        """``sessao_factory`` default é a ``SessionLocal`` da aplicação.

        Cada operação abre e fecha a própria sessão: o registro roda em segundo
        plano (fora do request), quando a sessão do request já foi encerrada.
        """
        self._llm = llm
        self._sessao_factory: FabricaSessao = sessao_factory or SessionLocal
        self._crawler: Crawler = crawler or fetch_clean
        self._limiar = limiar

    # ------------------------------------------------------------- registro
    async def registrar_url(self, usuario_id: str, url: str) -> str:
        """Baixa, fatia, vetoriza e grava a URL. Devolve o id do primeiro chunk.

        Nenhuma falha esperada sobe para o nó do grafo: página inacessível,
        não-HTML, grande demais, sem texto útil ou sem provedor de embeddings
        viram uma linha com ``status='erro'`` — é o que o dashboard mostra ao
        aluno (SPEC-RF05 §5) e o id dessa linha é o valor devolvido.

        Reprocessar a mesma URL **substitui** o material anterior: as linhas
        daquela ``url_origem`` são apagadas antes da nova gravação. Isso respeita
        a ``UniqueConstraint(usuario_id, url_origem, chunk_indice)``, remove o
        placeholder criado pela API e mantém uma URL sempre em um único estado.
        """
        try:
            pagina = await self._crawler(url)
            chunks = [
                trecho for trecho in map(str.strip, dividir_em_chunks(pagina.texto)) if trecho
            ]
            if not chunks:
                raise CrawlerError(f"Sem texto aproveitável em {url}.")
            vetores = await self._llm.embed(chunks, tipo="documento")
            if len(vetores) != len(chunks):
                raise LLMError(
                    "embedding", f"esperava {len(chunks)} vetores, veio outra quantidade"
                )
        except (CrawlerError, LLMError, SemProvedorDisponivel) as exc:
            log.warning("Material não processado (%s): %s", url, exc)
            return await self._gravar_erro(usuario_id, url)
        except SQLAlchemyError:
            log.exception("Falha de banco ao registrar material do usuário %s.", usuario_id)
            return ""

        try:
            return await self._gravar_chunks(usuario_id, url, pagina, chunks, vetores)
        except SQLAlchemyError:
            log.exception("Falha de banco ao gravar material do usuário %s.", usuario_id)
            return ""

    # ----------------------------------------------------------------- busca
    async def buscar(self, usuario_id: str, consulta: str, k: int = K_PADRAO) -> list[str]:
        """Top-k trechos do aluno por similaridade de cosseno, acima do limiar.

        Chamada em todo turno de conversa pelo nó ``recuperar_contexto``, então
        nunca levanta exceção: sem provedor de embeddings, sem material ou com
        banco indisponível, devolve lista vazia.
        """
        texto = consulta.strip()
        if not texto or k <= 0:
            return []
        try:
            vetores = await self._llm.embed([texto], tipo="consulta")
        except (LLMError, SemProvedorDisponivel) as exc:
            log.info("Busca de contexto sem embeddings: %s", exc)
            return []
        if not vetores:
            return []

        try:
            async with self._sessao_factory() as sessao:
                linhas = (
                    await sessao.execute(montar_consulta_similares(usuario_id, vetores[0], k))
                ).all()
        except SQLAlchemyError:
            log.exception("Falha na busca vetorial do usuário %s.", usuario_id)
            return []

        # O banco devolve DISTÂNCIA; o limiar do SPEC é de SIMILARIDADE.
        return [
            conteudo
            for conteudo, distancia in linhas
            if conteudo and similaridade_de_distancia(distancia) >= self._limiar
        ]

    # -------------------------------------------------------------- interno
    async def _gravar_chunks(
        self,
        usuario_id: str,
        url: str,
        pagina: PaginaLimpa,
        chunks: list[str],
        vetores: list[list[float]],
    ) -> str:
        """Regrava o material da URL: apaga o anterior e insere um chunk por linha."""
        titulo = pagina.titulo.strip() or None
        async with self._sessao_factory() as sessao:
            await self._remover_material(sessao, usuario_id, url)
            linhas = [
                MaterialContexto(
                    usuario_id=usuario_id,
                    # A URL gravada é a que o aluno enviou (a mesma do placeholder
                    # da API), não a resolvida após redirects.
                    url_origem=url,
                    titulo=titulo,
                    chunk_indice=indice,
                    conteudo_extraido=chunk,
                    status=StatusMaterial.PROCESSADO,
                    vetor_embedding=vetor,
                )
                for indice, (chunk, vetor) in enumerate(zip(chunks, vetores, strict=True))
            ]
            sessao.add_all(linhas)
            # O id sai no flush; lido antes do commit para não depender de refresh.
            await sessao.flush()
            material_id = linhas[0].id
            await sessao.commit()
        log.info("Material processado: %d chunks de %s.", len(linhas), url)
        return material_id

    async def _gravar_erro(self, usuario_id: str, url: str) -> str:
        """Marca a URL como ``erro`` (uma linha, sem conteúdo) para o dashboard."""
        try:
            async with self._sessao_factory() as sessao:
                await self._remover_material(sessao, usuario_id, url)
                linha = MaterialContexto(
                    usuario_id=usuario_id,
                    url_origem=url,
                    chunk_indice=0,
                    conteudo_extraido="",
                    status=StatusMaterial.ERRO,
                )
                sessao.add(linha)
                await sessao.flush()
                material_id = linha.id
                await sessao.commit()
            return material_id
        except SQLAlchemyError:
            log.exception("Falha de banco ao marcar material com erro (%s).", url)
            return ""

    @staticmethod
    async def _remover_material(sessao: AsyncSession, usuario_id: str, url: str) -> None:
        """Apaga as linhas da URL para o reprocessamento não violar a constraint."""
        await sessao.execute(
            delete(MaterialContexto).where(
                MaterialContexto.usuario_id == usuario_id,
                MaterialContexto.url_origem == url,
            )
        )


async def criar_rag_do_usuario(
    usuario_id: str,
    *,
    sessao_factory: FabricaSessao | None = None,
    chaves: dict[str, str] | None = None,
) -> RAGService:
    """Monta um ``RAGService`` com as chaves de API do próprio aluno.

    Usado pelo processamento em segundo plano da API (e por qualquer disparo
    fora de um request). As chaves são decifradas só aqui, ficam em memória no
    roteador e nunca são logadas (RNF01).
    """
    # Import local: mantém ``app.rag`` importável sem os adaptadores concretos.
    from app.llm.providers import embedding_padrao, provedores_padrao

    settings = get_settings()
    fabrica: FabricaSessao = sessao_factory or SessionLocal
    if chaves is None:
        async with fabrica() as sessao:
            chaves = await chaves_do_usuario(sessao, usuario_id)
    llm = LLMRouter(
        provedores=provedores_padrao(),
        chaves=chaves,
        preferencia_rapido=settings.llm_preferencia_rapido,
        preferencia_forte=settings.llm_preferencia_forte,
        embedding=embedding_padrao(settings),
    )
    return RAGService(llm, fabrica)


async def chaves_do_usuario(sessao: AsyncSession, usuario_id: str) -> dict[str, str]:
    """Decifra as chaves de LLM do aluno. Token ilegível é ignorado, não quebra."""
    config = await sessao.scalar(
        select(ConfiguracaoAPI).where(ConfiguracaoAPI.usuario_id == usuario_id)
    )
    if config is None:
        return {}
    cipher = TokenCipher(get_settings().master_key)
    chaves: dict[str, str] = {}
    for provedor in ("openai", "anthropic", "deepseek"):
        cifrado: str | None = getattr(config, f"token_{provedor}_criptografado", None)
        if not cifrado:
            continue
        try:
            chaves[provedor] = cipher.decrypt(cifrado, usuario_id)
        except CryptoError:
            log.warning("Token de %s ilegível para o usuário %s.", provedor, usuario_id)
    return chaves
