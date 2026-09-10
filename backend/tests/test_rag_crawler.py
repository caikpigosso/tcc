"""Crawler do RF05: ``robots.txt`` (SPEC §2) e validações de download.

**Nenhum teste toca a rede.** Todo o tráfego passa por um ``httpx.MockTransport``
injetado em ``fetch_clean``, que também registra os pedidos feitos — é assim que
se prova que uma página bloqueada não chega a ser baixada.
"""

from __future__ import annotations

from collections.abc import Iterator

import httpx
import pytest

from app.rag.crawler import (
    _CRAWL_DELAY_MAX,
    CrawlerError,
    RobotsBloqueado,
    _espera_por_crawl_delay,
    fetch_clean,
    limpar_cache_robots,
)

UA = "AILangBot/0.1 (+educacional)"

HTML = """<html><head><title>Notícia do dia</title></head>
<body><nav>menu inicio contato</nav>
<article><h1>Notícia do dia</h1>
<p>O texto principal do artigo fala sobre aprendizado de idiomas e prática
diária de conversação com um tutor paciente.</p>
<p>O segundo parágrafo traz mais conteúdo relevante para o aluno praticar a
leitura em outro idioma todos os dias.</p></article>
<footer>rodape direitos reservados</footer></body></html>"""


# --------------------------------------------------------------------- dublês


class Site:
    """Servidor falso: responde por caminho e guarda o que foi pedido.

    ``robots`` é o corpo do ``robots.txt`` (``None`` → 404). Passar
    ``robots_offline`` simula falha de rede ao buscá-lo.
    """

    def __init__(
        self,
        robots: str | None = None,
        *,
        paginas: dict[str, httpx.Response] | None = None,
        robots_offline: bool = False,
    ) -> None:
        self.robots = robots
        self.robots_offline = robots_offline
        self.paginas = paginas or {}
        self.pedidos: list[str] = []

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._responder)

    @property
    def caminhos(self) -> list[str]:
        return [httpx.URL(u).path for u in self.pedidos]

    def _responder(self, pedido: httpx.Request) -> httpx.Response:
        assert pedido.headers["user-agent"] == UA
        self.pedidos.append(str(pedido.url))
        if pedido.url.path == "/robots.txt":
            if self.robots_offline:
                raise httpx.ConnectTimeout("host fora do ar", request=pedido)
            if self.robots is None:
                return httpx.Response(404, text="not found")
            return httpx.Response(200, text=self.robots)
        padrao = httpx.Response(200, html=HTML)
        return self.paginas.get(pedido.url.path, padrao)


@pytest.fixture(autouse=True)
def _cache_limpo() -> Iterator[None]:
    """O cache de ``robots.txt`` é global: zera antes e depois de cada teste."""
    limpar_cache_robots()
    yield
    limpar_cache_robots()


# -------------------------------------------------------------- robots.txt


async def test_disallow_total_bloqueia_e_nem_baixa_a_pagina() -> None:
    site = Site("User-agent: *\nDisallow: /\n")

    with pytest.raises(CrawlerError) as erro:
        await fetch_clean("https://exemplo.com/artigo", transport=site.transport)

    assert isinstance(erro.value, RobotsBloqueado)  # subclasse, para quem quiser distinguir
    assert "robots.txt" in str(erro.value)
    assert site.caminhos == ["/robots.txt"]  # o GET da página não aconteceu


async def test_robots_permissivo_baixa_e_limpa_a_pagina() -> None:
    site = Site("User-agent: *\nDisallow:\n")

    pagina = await fetch_clean("https://exemplo.com/artigo", transport=site.transport)

    assert pagina.url == "https://exemplo.com/artigo"
    assert pagina.titulo == "Notícia do dia"
    assert "texto principal do artigo" in pagina.texto
    assert "menu inicio contato" not in pagina.texto
    assert "direitos reservados" not in pagina.texto
    assert site.caminhos == ["/robots.txt", "/artigo"]


async def test_disallow_de_caminho_vale_so_para_aquele_caminho() -> None:
    site = Site("User-agent: *\nDisallow: /privado/\n")

    with pytest.raises(CrawlerError):
        await fetch_clean("https://exemplo.com/privado/segredo", transport=site.transport)

    pagina = await fetch_clean("https://exemplo.com/publico/artigo", transport=site.transport)
    assert "texto principal do artigo" in pagina.texto


async def test_regra_do_nosso_user_agent_vence_o_curinga() -> None:
    site = Site(
        "User-agent: *\nAllow: /\n\nUser-agent: AILangBot\nDisallow: /reservado/\n",
    )

    with pytest.raises(CrawlerError):
        await fetch_clean("https://exemplo.com/reservado/x", transport=site.transport)

    pagina = await fetch_clean("https://exemplo.com/aberto/x", transport=site.transport)
    assert pagina.titulo == "Notícia do dia"


async def test_robots_ausente_libera_o_crawl() -> None:
    site = Site(None)  # 404 no /robots.txt

    pagina = await fetch_clean("https://exemplo.com/artigo", transport=site.transport)

    assert pagina.titulo == "Notícia do dia"
    assert site.caminhos == ["/robots.txt", "/artigo"]


async def test_falha_de_rede_no_robots_nao_vira_bloqueio() -> None:
    site = Site(robots_offline=True)

    pagina = await fetch_clean("https://exemplo.com/artigo", transport=site.transport)

    assert pagina.titulo == "Notícia do dia"


async def test_robots_e_buscado_uma_vez_por_host() -> None:
    site = Site("User-agent: *\nDisallow:\n")

    await fetch_clean("https://exemplo.com/um", transport=site.transport)
    await fetch_clean("https://exemplo.com/dois", transport=site.transport)

    assert site.caminhos == ["/robots.txt", "/um", "/dois"]


async def test_cache_limpo_faz_buscar_o_robots_de_novo() -> None:
    site = Site("User-agent: *\nDisallow:\n")

    await fetch_clean("https://exemplo.com/um", transport=site.transport)
    limpar_cache_robots()
    await fetch_clean("https://exemplo.com/dois", transport=site.transport)

    assert site.caminhos.count("/robots.txt") == 2


# -------------------------------------------------------------- crawl-delay


@pytest.mark.parametrize(
    ("robots", "esperado"),
    [
        ("User-agent: *\nDisallow:\n", 0.0),
        ("User-agent: *\nDisallow:\nCrawl-delay: 1\n", 1.0),
        ("User-agent: *\nDisallow:\nCrawl-delay: 120\n", _CRAWL_DELAY_MAX),
    ],
)
def test_crawl_delay_e_limitado_pelo_teto(robots: str, esperado: float) -> None:
    from urllib.robotparser import RobotFileParser

    regras = RobotFileParser()
    regras.parse(robots.splitlines())
    regras.modified()

    assert _espera_por_crawl_delay(regras) == esperado


async def test_crawl_delay_espera_antes_do_get_da_pagina(monkeypatch: pytest.MonkeyPatch) -> None:
    esperas: list[float] = []

    async def _falsa_espera(segundos: float) -> None:
        esperas.append(segundos)

    monkeypatch.setattr("app.rag.crawler._aguardar", _falsa_espera)
    site = Site("User-agent: *\nDisallow:\nCrawl-delay: 2\n")

    await fetch_clean("https://exemplo.com/artigo", transport=site.transport)

    assert esperas == [2.0]
    assert site.caminhos == ["/robots.txt", "/artigo"]


# ------------------------------------------------- validações já existentes


async def test_conteudo_nao_html_falha() -> None:
    site = Site(
        "User-agent: *\nDisallow:\n",
        paginas={"/arquivo.pdf": httpx.Response(200, headers={"content-type": "application/pdf"})},
    )

    with pytest.raises(CrawlerError, match="não-HTML"):
        await fetch_clean("https://exemplo.com/arquivo.pdf", transport=site.transport)


async def test_pagina_maior_que_2mb_falha() -> None:
    gigante = httpx.Response(
        200, headers={"content-type": "text/html"}, content=b"<p>a</p>" * 300_000
    )
    site = Site("User-agent: *\nDisallow:\n", paginas={"/grande": gigante})

    with pytest.raises(CrawlerError, match="2 MB"):
        await fetch_clean("https://exemplo.com/grande", transport=site.transport)


async def test_http_500_na_pagina_falha() -> None:
    site = Site("User-agent: *\nDisallow:\n", paginas={"/quebrada": httpx.Response(500)})

    with pytest.raises(CrawlerError, match="HTTP 500"):
        await fetch_clean("https://exemplo.com/quebrada", transport=site.transport)


async def test_erro_de_rede_na_pagina_falha() -> None:
    class SiteOffline(Site):
        def _responder(self, pedido: httpx.Request) -> httpx.Response:
            if pedido.url.path == "/robots.txt":
                return super()._responder(pedido)
            raise httpx.ConnectError("sem rota", request=pedido)

    site = SiteOffline("User-agent: *\nDisallow:\n")

    with pytest.raises(CrawlerError, match="Falha ao acessar"):
        await fetch_clean("https://exemplo.com/artigo", transport=site.transport)
