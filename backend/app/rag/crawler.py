"""Crawler de URL → texto limpo (RF05). Implementação completa na Fase 5."""

from __future__ import annotations

from dataclasses import dataclass

import httpx

_MAX_BYTES = 2 * 1024 * 1024
_TIMEOUT = 10.0
_UA = "AILangBot/0.1 (+educacional)"


@dataclass(frozen=True)
class PaginaLimpa:
    url: str
    titulo: str
    texto: str


class CrawlerError(Exception):
    """URL inacessível, não-HTML ou grande demais."""


async def fetch_clean(url: str) -> PaginaLimpa:
    """Baixa a página e extrai título + corpo principal."""
    async with httpx.AsyncClient(
        timeout=_TIMEOUT, follow_redirects=True, headers={"User-Agent": _UA}
    ) as client:
        try:
            resp = await client.get(url)
        except httpx.HTTPError as exc:
            raise CrawlerError(f"Falha ao acessar {url}: {exc}") from exc
    if resp.status_code >= 400:
        raise CrawlerError(f"HTTP {resp.status_code} em {url}")
    ctype = resp.headers.get("content-type", "")
    if "text/html" not in ctype:
        raise CrawlerError(f"Conteúdo não-HTML ({ctype}).")
    if len(resp.content) > _MAX_BYTES:
        raise CrawlerError("Página maior que 2 MB.")
    return limpar_html(url, resp.text)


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
