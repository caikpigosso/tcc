"""Serviço de RAG sobre pgvector (RF05): registro de URLs e busca por similaridade.

Pipeline de registro: placeholder ``processando`` → ``fetch_clean`` →
``dividir_em_chunks`` → ``LLMRouter.embed`` → uma linha em ``materiais_contexto``
por chunk, com o vetor de ``EMBEDDING_DIMS`` dimensões (1024 no modelo local
padrão — ADR-005).

Pipeline de busca: embedding da consulta → distância de cosseno (operador ``<=>``
do pgvector) → top-k do próprio aluno acima do limiar de similaridade.

**Durabilidade.** O placeholder é gravado e commitado *antes* do trabalho pesado.
Uma queda no meio do crawler ou dos embeddings deixa, portanto, uma linha em
``processando`` com o instante em que o aluno mandou o link — matéria-prima do
job ``retomar_materiais_travados`` (ver ``app/scheduler/jobs.py``). Sem ela, a
queda apagaria o material da existência e ninguém jamais o reprocessaria.

**Rótulo de controle.** Enquanto o material não está ``processado``, a coluna
``titulo`` guarda um rótulo de máquina (``processando:2``, ``erro:nao_html``,
``avisado:robots``) em vez do título da página, que ainda não existe. É ele que
carrega o motivo real da falha e o "já avisei o aluno" — o esquema atual não tem
coluna para nenhum dos dois. A conversão para texto de gente é
:func:`descricao_do_rotulo`.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime

from sqlalchemy import Select, delete, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import get_settings
from app.crypto import CryptoError, TokenCipher
from app.db import ConfiguracaoAPI, MaterialContexto, SessionLocal, StatusMaterial
from app.llm import LLMError, LLMRouter, SemProvedorDisponivel
from app.rag.crawler import (
    ConteudoNaoHTML,
    CrawlerError,
    PaginaGrandeDemais,
    PaginaInacessivel,
    PaginaLimpa,
    RobotsBloqueado,
    fetch_clean,
)
from app.rag.embeddings import dividir_em_chunks

log = logging.getLogger(__name__)

#: Similaridade mínima (0 a 1) para um trecho entrar no contexto — SPEC-RF05 §6.
#:
#: **Medido, não arbitrado** (ADR-005). Com o modelo local, pares realmente
#: relacionados ficam entre 0,51 e 0,71, e o melhor documento irrelevante não
#: passa de 0,27. O valor antigo, 0,75, vinha da suposição inicial de usar a API
#: da OpenAI e reprovaria *todos* os acertos: o RAG devolveria contexto vazio em
#: toda conversa, sem erro nenhum no log.
#:
#: Trocar de modelo de embeddings obriga a refazer essa medição — a escala de
#: similaridade é propriedade do par (modelo, formato do prompt), não uma
#: constante universal.
LIMIAR_SIMILARIDADE = 0.40

#: Quantidade padrão de trechos devolvidos pela busca (SPEC-RF05 §6).
K_PADRAO = 4

#: Assinatura do crawler; injetável para testes não tocarem a rede.
Crawler = Callable[[str], Awaitable[PaginaLimpa]]

FabricaSessao = async_sessionmaker[AsyncSession]


class SemTextoUtil(CrawlerError):
    """A página foi baixada, mas não sobrou texto que dê para indexar.

    Subclasse de :class:`CrawlerError` para quem só trata o erro genérico
    continuar funcionando; existe como tipo próprio para
    :func:`classificar_falha` não precisar adivinhar pela mensagem.
    """


# --------------------------------------------------------------- rótulo de controle
#: Prefixos do rótulo guardado em ``titulo`` enquanto o material não está ``processado``.
ROTULO_PROCESSANDO = "processando"
ROTULO_ERRO = "erro"
ROTULO_AVISADO = "avisado"

_PREFIXOS = frozenset({ROTULO_PROCESSANDO, ROTULO_ERRO, ROTULO_AVISADO})

#: Motivos de falha. Ficam no sufixo do rótulo (``erro:nao_html``) e escolhem a
#: frase que o aluno recebe no WhatsApp.
MOTIVO_ROBOTS = "robots"
MOTIVO_NAO_HTML = "nao_html"
MOTIVO_GRANDE_DEMAIS = "grande_demais"
MOTIVO_INACESSIVEL = "inacessivel"
MOTIVO_SEM_TEXTO = "sem_texto"
MOTIVO_EMBEDDING = "embedding"
MOTIVO_TEMPO_ESGOTADO = "tempo_esgotado"
MOTIVO_DESCONHECIDO = "desconhecido"

#: Frase enviada ao aluno por motivo (SPEC-RF05: "URL inválida/404 → tutor avisa
#: que não conseguiu ler"). Cada uma diz o que houve de fato, não "deu erro".
MENSAGENS_DE_FALHA: dict[str, str] = {
    MOTIVO_ROBOTS: (
        "Não consegui usar {url}: o site não permite que as páginas dele sejam "
        "lidas por robôs (robots.txt). Se puder, me mande o texto por aqui."
    ),
    MOTIVO_NAO_HTML: (
        "Não consegui usar {url}: o link não abre uma página de texto — parece "
        "ser um arquivo (PDF, vídeo ou imagem). Por enquanto só leio páginas web."
    ),
    MOTIVO_GRANDE_DEMAIS: (
        "Não consegui usar {url}: a página é grande demais (passa de 2 MB). "
        "Tente me mandar o link de uma parte só."
    ),
    MOTIVO_INACESSIVEL: (
        "Não consegui usar {url}: o site não respondeu ou a página não existe "
        "mais. Confere o link e manda de novo?"
    ),
    MOTIVO_SEM_TEXTO: (
        "Não consegui usar {url}: a página abriu, mas não achei texto para ler "
        "nela. Talvez o conteúdo só apareça depois de fazer login."
    ),
    MOTIVO_EMBEDDING: (
        "Li {url}, mas não consegui preparar o conteúdo para as nossas conversas. "
        "Dá uma olhada nas suas chaves de API no painel e me manda o link de novo."
    ),
    MOTIVO_TEMPO_ESGOTADO: (
        "Tentei várias vezes e não consegui terminar de ler {url}. Desisti por "
        "ora — se ainda quiser, me manda o link outra hora."
    ),
    MOTIVO_DESCONHECIDO: (
        "Não consegui usar {url}. Se ainda quiser, me manda o link de novo mais tarde."
    ),
}

#: Mesma informação, curta, para o badge do dashboard (RF06).
DESCRICOES_DE_FALHA: dict[str, str] = {
    MOTIVO_ROBOTS: "O site não permite indexação (robots.txt).",
    MOTIVO_NAO_HTML: "O link não é uma página de texto.",
    MOTIVO_GRANDE_DEMAIS: "Página maior que 2 MB.",
    MOTIVO_INACESSIVEL: "Site fora do ar ou página inexistente.",
    MOTIVO_SEM_TEXTO: "A página não tem texto aproveitável.",
    MOTIVO_EMBEDDING: "Falha ao gerar os embeddings do conteúdo.",
    MOTIVO_TEMPO_ESGOTADO: "Não foi possível terminar a leitura.",
    MOTIVO_DESCONHECIDO: "Não foi possível ler a página.",
}

#: O ``crawler`` distingue os casos só pelo texto da exceção — todos são
#: ``CrawlerError``. Estes são os trechos estáveis dessas mensagens. Quando
#: ``crawler.py`` ganhar subclasses próprias, estas pistas somem.


def rotulo_processando(tentativa: int = 0) -> str:
    """Rótulo do placeholder. ``tentativa`` conta as retomadas feitas pelo job."""
    return f"{ROTULO_PROCESSANDO}:{max(tentativa, 0)}"


def rotulo_erro(motivo: str, *, avisado: bool = False) -> str:
    """Rótulo de um material com erro; ``avisado`` marca que o aluno já soube."""
    prefixo = ROTULO_AVISADO if avisado else ROTULO_ERRO
    return f"{prefixo}:{motivo or MOTIVO_DESCONHECIDO}"


def _partes_do_rotulo(rotulo: str | None) -> tuple[str, str]:
    """``("erro", "nao_html")``; ``("", "")`` para título real ou rótulo estranho."""
    if not rotulo:
        return "", ""
    prefixo, _, sufixo = rotulo.partition(":")
    if prefixo not in _PREFIXOS:
        return "", ""
    return prefixo, sufixo


def tentativa_do_rotulo(rotulo: str | None) -> int:
    """Quantas vezes o job já retomou este material (0 se nunca, ou rótulo ilegível)."""
    prefixo, sufixo = _partes_do_rotulo(rotulo)
    if prefixo != ROTULO_PROCESSANDO:
        return 0
    try:
        return max(int(sufixo), 0)
    except ValueError:
        return 0


def motivo_do_rotulo(rotulo: str | None) -> str:
    """Motivo da falha guardado no rótulo; string vazia se o material não falhou."""
    prefixo, sufixo = _partes_do_rotulo(rotulo)
    if prefixo not in {ROTULO_ERRO, ROTULO_AVISADO}:
        return ""
    return sufixo or MOTIVO_DESCONHECIDO


def aviso_pendente(rotulo: str | None) -> bool:
    """``True`` enquanto o aluno **não** foi avisado desta falha."""
    return _partes_do_rotulo(rotulo)[0] == ROTULO_ERRO


def mensagem_de_falha(motivo: str, url: str) -> str:
    """Texto em PT-BR que o tutor manda ao aluno quando a URL não pôde ser usada."""
    modelo = MENSAGENS_DE_FALHA.get(motivo) or MENSAGENS_DE_FALHA[MOTIVO_DESCONHECIDO]
    return modelo.format(url=url)


def descricao_do_rotulo(rotulo: str | None) -> str | None:
    """Traduz o rótulo de controle para o dashboard.

    ``None`` para o placeholder (o próprio status já diz "processando") e para
    material sem rótulo. Um valor que não seja rótulo — o título real de uma
    página, ou um registro anterior a este formato — volta como está.
    """
    prefixo, sufixo = _partes_do_rotulo(rotulo)
    if prefixo == ROTULO_PROCESSANDO:
        return None
    if prefixo in {ROTULO_ERRO, ROTULO_AVISADO}:
        return DESCRICOES_DE_FALHA.get(sufixo) or DESCRICOES_DE_FALHA[MOTIVO_DESCONHECIDO]
    return rotulo


def classificar_falha(exc: BaseException) -> str:
    """Descobre o motivo real por trás da exceção do pipeline.

    Tudo sai do **tipo** da exceção. A versão anterior lia a mensagem de erro
    para separar não-HTML de página grande demais, o que quebraria em silêncio
    assim que alguém reescrevesse um desses textos — e o aluno passaria a
    receber o aviso genérico. Motivo desconhecido nunca vira exceção: cai em
    ``desconhecido`` e o aviso genérico é enviado de propósito.
    """
    if isinstance(exc, RobotsBloqueado):
        return MOTIVO_ROBOTS
    if isinstance(exc, ConteudoNaoHTML):
        return MOTIVO_NAO_HTML
    if isinstance(exc, PaginaGrandeDemais):
        return MOTIVO_GRANDE_DEMAIS
    if isinstance(exc, PaginaInacessivel):
        return MOTIVO_INACESSIVEL
    if isinstance(exc, SemTextoUtil):
        return MOTIVO_SEM_TEXTO
    if isinstance(exc, (LLMError, SemProvedorDisponivel)):
        return MOTIVO_EMBEDDING
    if isinstance(exc, CrawlerError):  # subclasse nova ainda não mapeada
        return MOTIVO_INACESSIVEL
    return MOTIVO_DESCONHECIDO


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

        Antes de qualquer trabalho pesado grava — e **commita** — o placeholder
        ``processando``. Esse commit é o que torna a indexação durável: se o
        processo morrer no meio (o caminho do WhatsApp roda em segundo plano,
        depois do "Recebi o link!"), sobra uma linha em ``processando`` que o
        job ``retomar_materiais_travados`` encontra e reprocessa. É também o que
        faz o dashboard mostrar "processando" honestamente enquanto isso.

        Nenhuma falha esperada sobe para o nó do grafo: página inacessível,
        não-HTML, grande demais, sem texto útil ou sem provedor de embeddings
        viram uma linha com ``status='erro'`` — cujo rótulo carrega o motivo real
        (SPEC-RF05 §5) — e o id dessa linha é o valor devolvido.

        Reprocessar a mesma URL **substitui** o material anterior: as linhas
        daquela ``url_origem`` são apagadas antes da nova gravação. Isso respeita
        a ``UniqueConstraint(usuario_id, url_origem, chunk_indice)``, remove o
        placeholder criado pela API e mantém uma URL sempre em um único estado.
        """
        if not await self._abrir_processamento(usuario_id, url):
            # Sem o placeholder não há rastro para retomar depois; melhor não
            # gastar crawler e embeddings num trabalho que ninguém vai receber.
            return ""
        return await self._processar(usuario_id, url)

    async def reprocessar_url(self, usuario_id: str, url: str) -> str:
        """Retoma um material que ficou preso em ``processando`` (job do scheduler).

        Diferença única para :meth:`registrar_url`: **não** abre placeholder novo.
        A linha já existe — foi ela que o job encontrou travada — e é o
        ``criado_em`` dela que mede o prazo de desistência. Recriá-la zeraria
        esse relógio e o material seria retomado para sempre.
        """
        return await self._processar(usuario_id, url)

    async def _processar(self, usuario_id: str, url: str) -> str:
        """Crawler → chunks → embeddings → gravação. Só isso; sem placeholder."""
        try:
            pagina = await self._crawler(url)
            chunks = [
                trecho for trecho in map(str.strip, dividir_em_chunks(pagina.texto)) if trecho
            ]
            if not chunks:
                raise SemTextoUtil(f"Sem texto aproveitável em {url}.")
            vetores = await self._llm.embed(chunks, tipo="documento")
            if len(vetores) != len(chunks):
                raise LLMError(
                    "embedding", f"esperava {len(chunks)} vetores, veio outra quantidade"
                )
        except (CrawlerError, LLMError, SemProvedorDisponivel) as exc:
            motivo = classificar_falha(exc)
            log.warning("Material não processado (%s) [%s]: %s", url, motivo, exc)
            return await self._gravar_erro(usuario_id, url, motivo)
        except SQLAlchemyError:
            log.exception("Falha de banco ao registrar material do usuário %s.", usuario_id)
            return ""

        try:
            return await self._gravar_chunks(usuario_id, url, pagina, chunks, vetores)
        except SQLAlchemyError:
            # A linha em ``processando`` continua lá: o job tenta de novo.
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
    async def _abrir_processamento(self, usuario_id: str, url: str) -> str:
        """Grava e commita o placeholder ``processando`` antes do trabalho pesado.

        Vale para os dois caminhos de entrada: o ``POST /materiais``, que já
        gravava o seu, e o do WhatsApp, que não gravava nada até o fim. Um
        registro anterior da mesma URL sai junto — o aluno reenviar o link é um
        pedido novo, e o relógio da desistência recomeça daqui.
        """
        try:
            async with self._sessao_factory() as sessao:
                await self._remover_material(sessao, usuario_id, url)
                linha = MaterialContexto(
                    usuario_id=usuario_id,
                    url_origem=url,
                    titulo=rotulo_processando(),
                    chunk_indice=0,
                    conteudo_extraido="",
                    status=StatusMaterial.PROCESSANDO,
                )
                sessao.add(linha)
                # O id sai no flush; lido antes do commit para não depender de refresh.
                await sessao.flush()
                material_id = linha.id
                await sessao.commit()
            return material_id
        except SQLAlchemyError:
            log.exception("Falha de banco ao abrir o material do usuário %s.", usuario_id)
            return ""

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
            recebido_em = await self._recebido_em(sessao, usuario_id, url)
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
            for linha in linhas:
                self._preservar_recebimento(linha, recebido_em)
            sessao.add_all(linhas)
            await sessao.flush()
            material_id = linhas[0].id
            await sessao.commit()
        log.info("Material processado: %d chunks de %s.", len(linhas), url)
        return material_id

    async def _gravar_erro(self, usuario_id: str, url: str, motivo: str) -> str:
        """Marca a URL como ``erro`` (uma linha, sem conteúdo) para o dashboard.

        O ``motivo`` fica no rótulo (``erro:nao_html``) — é dele que sai o texto
        do aviso ao aluno, e o prefixo ``erro`` (em vez de ``avisado``) é o que
        diz ao job que esse aviso ainda não foi dado.
        """
        try:
            async with self._sessao_factory() as sessao:
                recebido_em = await self._recebido_em(sessao, usuario_id, url)
                await self._remover_material(sessao, usuario_id, url)
                linha = MaterialContexto(
                    usuario_id=usuario_id,
                    url_origem=url,
                    titulo=rotulo_erro(motivo),
                    chunk_indice=0,
                    conteudo_extraido="",
                    status=StatusMaterial.ERRO,
                )
                self._preservar_recebimento(linha, recebido_em)
                sessao.add(linha)
                await sessao.flush()
                material_id = linha.id
                await sessao.commit()
            return material_id
        except SQLAlchemyError:
            log.exception("Falha de banco ao marcar material com erro (%s).", url)
            return ""

    @staticmethod
    async def _recebido_em(sessao: AsyncSession, usuario_id: str, url: str) -> datetime | None:
        """``criado_em`` do placeholder — o instante em que o aluno mandou o link.

        Preservado no resultado para o dashboard mostrar quando o link chegou, e
        não quando a indexação por fim terminou (que, com retomadas, pode ser
        horas depois).
        """
        recebido = await sessao.scalar(
            select(func.min(MaterialContexto.criado_em)).where(
                MaterialContexto.usuario_id == usuario_id,
                MaterialContexto.url_origem == url,
            )
        )
        return recebido if isinstance(recebido, datetime) else None

    @staticmethod
    def _preservar_recebimento(linha: MaterialContexto, recebido_em: datetime | None) -> None:
        """Copia o ``criado_em`` do placeholder; sem ele, vale o default do banco.

        Atribuir ``None`` gravaria NULL numa coluna ``NOT NULL`` em vez de deixar
        o ``server_default`` agir — daí a atribuição ser condicional.
        """
        if recebido_em is not None:
            linha.criado_em = recebido_em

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
