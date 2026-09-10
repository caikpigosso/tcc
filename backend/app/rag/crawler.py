"""Crawler de URL → texto limpo (RF05), obedecendo ao ``robots.txt`` do host.

Ordem de um ``fetch_clean``: consulta o ``robots.txt`` da origem (com cache por
host) → decide pelo nosso ``User-Agent`` → baixa a página → valida
``content-type``/tamanho → extrai título e corpo principal.

O arquivo é interpretado pelo :class:`urllib.robotparser.RobotFileParser` da
biblioteca padrão, mas **baixado com httpx**: o ``read()`` do próprio parser usa
``urllib`` de forma bloqueante e travaria o event loop.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

import httpx

log = logging.getLogger(__name__)

_MAX_BYTES = 2 * 1024 * 1024
_TIMEOUT = 10.0
_UA = "AILangBot/0.1 (+educacional)"

#: Timeout do ``robots.txt``: menor que o da página, por ser passo acessório.
_ROBOTS_TIMEOUT = 5.0
#: Um ``robots.txt`` maior que isto é abuso/erro de configuração — ignorado.
_ROBOTS_MAX_BYTES = 512 * 1024
#: Validade do cache de regras por host (1 h).
_ROBOTS_TTL = 3600.0
#: Teto para o ``Crawl-delay`` obedecido, para não segurar o request do aluno.
_CRAWL_DELAY_MAX = 2.0

#: Regras por origem (``esquema://host:porta``): instante da busca + regras.
#: ``None`` significa "sem regras aplicáveis" — liberado.
_cache_robots: dict[str, tuple[float, RobotFileParser | None]] = {}


@dataclass(frozen=True)
class PaginaLimpa:
    url: str
    titulo: str
    texto: str


class CrawlerError(Exception):
    """Falha ao obter a página. As subclasses dizem o motivo.

    Quem só quer saber que deu errado captura esta; quem precisa explicar ao
    aluno o que houve usa ``isinstance`` sobre as subclasses, em vez de ler a
    mensagem de erro (que muda ao ser reescrita).
    """


class PaginaInacessivel(CrawlerError):
    """Erro de rede, timeout ou resposta HTTP >= 400."""


class ConteudoNaoHTML(CrawlerError):
    """O recurso existe, mas não é uma página HTML (PDF, imagem, JSON…)."""


class PaginaGrandeDemais(CrawlerError):
    """A página passa do limite de download."""


class RobotsBloqueado(CrawlerError):
    """O ``robots.txt`` do host proíbe o nosso ``User-Agent`` nesta URL.

    Subclasse de :class:`CrawlerError` de propósito: quem já trata o erro
    genérico (``RAGService.registrar_url`` grava ``status='erro'``) continua
    funcionando, e quem quiser distinguir o bloqueio consegue.
    """


def limpar_cache_robots() -> None:
    """Esvazia o cache de ``robots.txt``. Usado entre testes e ao reindexar."""
    _cache_robots.clear()


async def fetch_clean(
    url: str, *, transport: httpx.AsyncBaseTransport | None = None
) -> PaginaLimpa:
    """Baixa a página e extrai título + corpo principal.

    ``transport`` é ponto de injeção para teste (``httpx.MockTransport``); em
    produção fica ``None`` e o httpx monta o transporte real. A assinatura
    pública continua sendo ``fetch_clean(url)``.
    """
    async with httpx.AsyncClient(
        timeout=_TIMEOUT,
        follow_redirects=True,
        headers={"User-Agent": _UA},
        transport=transport,
    ) as client:
        await _garantir_permissao(client, url)
        try:
            resp = await client.get(url)
        except httpx.HTTPError as exc:
            raise PaginaInacessivel(f"Falha ao acessar {url}: {exc}") from exc
    if resp.status_code >= 400:
        raise PaginaInacessivel(f"HTTP {resp.status_code} em {url}")
    ctype = resp.headers.get("content-type", "")
    if "text/html" not in ctype:
        raise ConteudoNaoHTML(f"Conteúdo não-HTML ({ctype}).")
    if len(resp.content) > _MAX_BYTES:
        raise PaginaGrandeDemais("Página maior que 2 MB.")
    return limpar_html(url, resp.text)


async def _garantir_permissao(client: httpx.AsyncClient, url: str) -> None:
    """Levanta :class:`RobotsBloqueado` se o host proibir esta URL.

    Sem regras (arquivo ausente ou inacessível) o crawl segue: é o padrão da
    web tratar a ausência de ``robots.txt`` como permissão.
    """
    regras = await _regras_do_host(client, url)
    if regras is None:
        return
    if not regras.can_fetch(_UA, url):
        raise RobotsBloqueado(f"O site não permite a indexação de {url} (robots.txt).")
    espera = _espera_por_crawl_delay(regras)
    if espera:
        await _aguardar(espera)


async def _regras_do_host(client: httpx.AsyncClient, url: str) -> RobotFileParser | None:
    """Devolve as regras da origem da ``url``, do cache ou da rede.

    O cache evita rebuscar o arquivo a cada URL do mesmo domínio — o
    ``registrar_url`` costuma receber várias do mesmo site. Duas buscas
    simultâneas para o mesmo host podem baixar o arquivo duas vezes; o custo é
    menor que o de coordenar locks aqui.
    """
    partes = urlsplit(url)
    if not partes.netloc:
        return None
    origem = urlunsplit((partes.scheme, partes.netloc, "", "", ""))
    agora = time.monotonic()
    guardado = _cache_robots.get(origem)
    if guardado is not None and agora - guardado[0] < _ROBOTS_TTL:
        return guardado[1]
    regras = await _baixar_robots(client, origem)
    _cache_robots[origem] = (agora, regras)
    return regras


async def _baixar_robots(client: httpx.AsyncClient, origem: str) -> RobotFileParser | None:
    """Busca e interpreta ``<origem>/robots.txt``; ``None`` = sem regras.

    Qualquer resposta que não seja um ``200`` legível vira "liberado": o 404 é
    ausência de regras, e falha de rede/timeout é problema **nosso** — virar
    bloqueio transformaria uma instabilidade em material com erro para o aluno.
    """
    alvo = f"{origem}/robots.txt"
    try:
        resp = await client.get(alvo, timeout=_ROBOTS_TIMEOUT)
    except httpx.HTTPError as exc:
        log.warning("robots.txt de %s inacessível (%s); seguindo com o crawl.", origem, exc)
        return None
    if resp.status_code != 200:
        log.debug("robots.txt de %s devolveu HTTP %s; sem regras.", origem, resp.status_code)
        return None
    if len(resp.content) > _ROBOTS_MAX_BYTES:
        log.warning(
            "robots.txt de %s grande demais (%d bytes); ignorado.", origem, len(resp.content)
        )
        return None
    regras = RobotFileParser()
    regras.parse(resp.text.splitlines())
    # Carimba a leitura: com ``last_checked`` zerado o parser recusa tudo.
    regras.modified()
    return regras


def _espera_por_crawl_delay(regras: RobotFileParser) -> float:
    """Converte o ``Crawl-delay`` da origem em segundos de espera, com teto.

    O diretivo pede espaçamento entre requisições ao mesmo host; como já
    fizemos uma (o próprio ``robots.txt``), esperar antes do GET da página
    honra esse espaçamento. O teto de ``_CRAWL_DELAY_MAX`` existe porque hosts
    declaram valores de minutos, pensados em crawlers de varredura — aqui é
    uma página só, pedida pelo aluno, que está esperando resposta.
    """
    bruto = regras.crawl_delay(_UA)
    if bruto is None:
        return 0.0
    try:
        segundos = float(bruto)
    except (TypeError, ValueError):
        return 0.0
    return min(max(segundos, 0.0), _CRAWL_DELAY_MAX)


async def _aguardar(segundos: float) -> None:
    """Espera do ``Crawl-delay``. Isolada para o teste não dormir de verdade."""
    await asyncio.sleep(segundos)


def limpar_html(url: str, html: str) -> PaginaLimpa:
    """Extrai título e texto principal (readability + BeautifulSoup)."""
    from bs4 import BeautifulSoup  # import local: dependência pesada
    from readability import Document

    doc = Document(html)
    titulo = (doc.short_title() or "").strip()
    soup = BeautifulSoup(doc.summary(html_partial=True), "html.parser")
    for tag in soup(["script", "style", "nav", "footer", "header", "aside"]):
        tag.decompose()
    texto = " ".join(soup.get_text(" ").split())
    return PaginaLimpa(url=url, titulo=titulo[:300], texto=texto[:20_000])
