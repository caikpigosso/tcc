"""Observabilidade por logs estruturados (Fase 6 do roadmap).

Cobre as quatro peças de ``app/observabilidade.py``: o formato do evento (JSON
válido, campos extras, exceção), a correlação por turno — inclusive com duas
corrotinas concorrentes, que é o ponto onde um identificador global falharia —,
o filtro que redige chaves de API e as métricas de fim de turno. No fim, o
middleware HTTP: identificador respeitado, evento registrado, exceção intacta.

Nenhum teste mexe no logger raiz sem devolver o estado (``raiz_intacta``): a
suíte inteira compartilha essa configuração.
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
from collections.abc import Callable, Iterator
from datetime import datetime
from typing import Any

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.observabilidade import (
    CAMPO_CORRELACAO,
    HEADER_CORRELACAO,
    FiltroSeguranca,
    FormatadorJSON,
    FormatadorLegivel,
    MiddlewareCorrelacao,
    configurar_logging,
    correlacao_atual,
    escolher_formatador,
    escopo_correlacao,
    medir_turno,
    metricas_atuais,
    normalizar_id,
    registrar_llm_no_turno,
)

LOGGER_DE_TESTE = "teste.observabilidade"
LOGGER_REQUISICOES = "app.observabilidade.requisicao"
LOGGER_METRICAS = "app.observabilidade.metricas"

#: Formato plausível de chave de API — jamais uma chave real, obviamente.
CHAVE_FALSA = "sk-proj-abcdef1234567890XYZ"


# ------------------------------------------------------------------------ dublês
class Captura(logging.Handler):
    """Manipulador que guarda as linhas já formatadas, como sairiam na saída real.

    Traz o :class:`FiltroSeguranca` junto porque é assim que o manipulador de
    verdade é montado — o teste de redação depende disso.
    """

    def __init__(self, formatador: logging.Formatter) -> None:
        super().__init__()
        self.setFormatter(formatador)
        self.addFilter(FiltroSeguranca())
        self.linhas: list[str] = []

    def emit(self, registro: logging.LogRecord) -> None:
        self.linhas.append(self.format(registro))

    @property
    def eventos(self) -> list[dict[str, Any]]:
        """As linhas capturadas, decodificadas (falha se não for JSON válido)."""
        return [json.loads(linha) for linha in self.linhas]

    def unico(self) -> dict[str, Any]:
        assert len(self.linhas) == 1, f"esperava um evento, veio {len(self.linhas)}"
        return self.eventos[0]


class FluxoFalso(io.StringIO):
    """Saída com ``isatty()`` controlável, para testar a escolha automática."""

    def __init__(self, terminal: bool) -> None:
        super().__init__()
        self._terminal = terminal

    def isatty(self) -> bool:
        return self._terminal


# ---------------------------------------------------------------------- fixtures
@pytest.fixture(autouse=True)
def raiz_intacta() -> Iterator[None]:
    """Devolve o logger raiz como estava — configurar logging é global."""
    raiz = logging.getLogger()
    manipuladores = list(raiz.handlers)
    nivel = raiz.level
    yield
    raiz.handlers[:] = manipuladores
    raiz.setLevel(nivel)


@pytest.fixture
def capturar() -> Iterator[Callable[..., Captura]]:
    """Fábrica: liga uma :class:`Captura` a um logger e desliga no fim."""
    ligados: list[tuple[logging.Logger, Captura, int]] = []

    def _fazer(nome: str = LOGGER_DE_TESTE, formatador: logging.Formatter | None = None) -> Captura:
        alvo = logging.getLogger(nome)
        captura = Captura(formatador or FormatadorJSON())
        ligados.append((alvo, captura, alvo.level))
        alvo.addHandler(captura)
        alvo.setLevel(logging.DEBUG)
        return captura

    yield _fazer
    for alvo, captura, nivel in ligados:
        alvo.removeHandler(captura)
        alvo.setLevel(nivel)


@pytest.fixture
def registrador() -> logging.Logger:
    return logging.getLogger(LOGGER_DE_TESTE)


# ------------------------------------------------------------------- formatação
def test_evento_sai_como_json_valido_com_os_campos_esperados(capturar, registrador) -> None:
    captura = capturar()

    registrador.info("Sessão %s encerrada.", "s-1")

    evento = captura.unico()
    assert evento["nivel"] == "INFO"
    assert evento["logger"] == LOGGER_DE_TESTE
    assert evento["mensagem"] == "Sessão s-1 encerrada."
    # ISO 8601 com fuso — parseável por qualquer coletor.
    assert datetime.fromisoformat(evento["instante"]).tzinfo is not None


def test_uma_linha_por_evento(capturar, registrador) -> None:
    captura = capturar()

    registrador.info("Primeiro.")
    registrador.warning("Segundo.")

    assert len(captura.linhas) == 2
    assert all("\n" not in linha for linha in captura.linhas)
    assert [e["nivel"] for e in captura.eventos] == ["INFO", "WARNING"]


def test_campos_extras_viram_campos_do_evento(capturar, registrador) -> None:
    captura = capturar()

    registrador.info(
        "Turno concluído.",
        extra={"usuario_id": "u-1", "sessao_id": "s-1", "duracao_ms": 812.5, "tokens": 340},
    )

    evento = captura.unico()
    assert evento["usuario_id"] == "u-1"
    assert evento["sessao_id"] == "s-1"
    assert evento["duracao_ms"] == 812.5
    assert evento["tokens"] == 340


def test_extra_com_objeto_estranho_nao_derruba_o_log(capturar, registrador) -> None:
    """Um valor não serializável vira texto em vez de estourar TypeError."""
    captura = capturar()

    registrador.info("Evento.", extra={"objeto": object()})

    assert isinstance(captura.unico()["objeto"], str)


def test_excecao_nao_quebra_o_json(capturar, registrador) -> None:
    captura = capturar()

    try:
        raise ValueError("provedor indisponível")
    except ValueError:
        registrador.exception("Falha ao processar turno.", extra={"sessao_id": "s-9"})

    evento = captura.unico()  # já falharia aqui se o JSON tivesse quebrado
    assert evento["excecao"] == "ValueError"
    assert "Traceback" in evento["traceback"]
    assert "ValueError: provedor indisponível" in evento["traceback"]
    assert evento["sessao_id"] == "s-9"
    # O traceback é multilinha, mas dentro da string JSON: o evento continua em uma linha.
    assert "\n" not in captura.linhas[0]


def test_formato_legivel_traz_a_mesma_informacao(capturar, registrador) -> None:
    captura = capturar(formatador=FormatadorLegivel())

    with escopo_correlacao("abc123"):
        registrador.info("Requisição concluída.", extra={"status": 200})

    linha = captura.linhas[0]
    assert "[abc123]" in linha
    assert "Requisição concluída." in linha
    assert "status=200" in linha


def test_escolha_do_formato_segue_o_destino(monkeypatch) -> None:
    """Sem variável de ambiente: terminal pede legível; arquivo/pipe pede JSON."""
    monkeypatch.delenv("AILANG_LOG_FORMATO", raising=False)

    assert isinstance(escolher_formatador(None, FluxoFalso(terminal=True)), FormatadorLegivel)
    assert isinstance(escolher_formatador(None, FluxoFalso(terminal=False)), FormatadorJSON)

    monkeypatch.setenv("AILANG_LOG_FORMATO", "json")
    assert isinstance(escolher_formatador(None, FluxoFalso(terminal=True)), FormatadorJSON)
    # O argumento explícito ganha da variável de ambiente.
    assert isinstance(escolher_formatador("legivel", FluxoFalso(terminal=False)), FormatadorLegivel)


# -------------------------------------------------------------------- correlação
def test_eventos_do_escopo_carregam_o_identificador(capturar, registrador) -> None:
    captura = capturar()

    with escopo_correlacao("turno-1") as correlacao:
        registrador.info("Mensagem recebida.")

    assert correlacao == "turno-1"
    assert captura.unico()[CAMPO_CORRELACAO] == "turno-1"


def test_fora_do_escopo_nao_ha_correlacao(capturar, registrador) -> None:
    """Job do scheduler e código de subida registram sem escopo — e isso é normal."""
    captura = capturar()

    registrador.info("Scheduler iniciado.")

    assert CAMPO_CORRELACAO not in captura.unico()
    assert correlacao_atual() is None


def test_escopos_em_sequencia_nao_vazam(capturar, registrador) -> None:
    captura = capturar()

    with escopo_correlacao("turno-1"):
        registrador.info("Um.")
    registrador.info("Entre os turnos.")
    with escopo_correlacao("turno-2"):
        registrador.info("Dois.")

    primeiro, meio, segundo = captura.eventos
    assert primeiro[CAMPO_CORRELACAO] == "turno-1"
    assert CAMPO_CORRELACAO not in meio
    assert segundo[CAMPO_CORRELACAO] == "turno-2"
    assert correlacao_atual() is None


def test_escopos_aninhados_restauram_o_anterior(capturar, registrador) -> None:
    captura = capturar()

    with escopo_correlacao("externo"):
        registrador.info("Antes.")
        with escopo_correlacao("interno"):
            registrador.info("Dentro.")
        registrador.info("Depois.")

    assert [e[CAMPO_CORRELACAO] for e in captura.eventos] == ["externo", "interno", "externo"]


def test_identificador_gerado_quando_nao_vem_nenhum(capturar, registrador) -> None:
    captura = capturar()

    with escopo_correlacao() as um:
        registrador.info("Primeiro turno.")
    with escopo_correlacao() as outro:
        registrador.info("Segundo turno.")

    assert um != outro
    assert [e[CAMPO_CORRELACAO] for e in captura.eventos] == [um, outro]


@pytest.mark.parametrize(
    ("entrada", "esperado"),
    [
        ("req-123", "req-123"),
        ("  req-123  ", "req-123"),
        # Quebra de linha permitiria forjar um evento inteiro dentro do log.
        ('req\n{"nivel":"INFO"}', "reqnivel:INFO"),
        ("x" * 200, "x" * 64),
        ("", None),
        (None, None),
        ("////", None),
    ],
)
def test_identificador_do_cliente_e_higienizado(entrada, esperado) -> None:
    assert normalizar_id(entrada) == esperado


async def test_corrotinas_concorrentes_nao_misturam_identificadores(capturar) -> None:
    """O coração da funcionalidade: dois alunos atendidos ao mesmo tempo.

    Cada corrotina abre o próprio escopo e registra eventos entremeados de
    ``await``. Como o identificador vive em ``ContextVar``, cada tarefa enxerga
    a própria cópia — nada de um turno aparece marcado com o id do outro.
    """
    captura = capturar()
    registrador = logging.getLogger(LOGGER_DE_TESTE)

    async def turno(aluno: str) -> None:
        with escopo_correlacao(f"turno-{aluno}"):
            for passo in range(3):
                await asyncio.sleep(0)  # devolve o controle ao laço: as tarefas se intercalam
                assert correlacao_atual() == f"turno-{aluno}"
                registrador.info("Passo.", extra={"aluno": aluno, "passo": passo})

    await asyncio.gather(turno("a"), turno("b"))

    eventos = captura.eventos
    assert len(eventos) == 6
    for evento in eventos:
        assert evento[CAMPO_CORRELACAO] == f"turno-{evento['aluno']}"
    # E os eventos de fato se intercalaram — sem isso o teste não provaria nada.
    assert [e["aluno"] for e in eventos] != ["a", "a", "a", "b", "b", "b"]
    assert correlacao_atual() is None


async def test_correlacao_sobrevive_ao_await(capturar, registrador) -> None:
    captura = capturar()

    with escopo_correlacao("turno-longo"):
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        registrador.info("Depois de dois awaits.")

    assert captura.unico()[CAMPO_CORRELACAO] == "turno-longo"


# --------------------------------------------------------------------- segurança
def test_filtro_redige_chave_de_api_no_argumento(capturar, registrador) -> None:
    captura = capturar()

    registrador.warning("Provedor recusou a chave %s.", CHAVE_FALSA)

    evento = captura.unico()
    assert CHAVE_FALSA not in json.dumps(evento)
    assert "***" in evento["mensagem"]


def test_filtro_redige_chave_no_texto_da_mensagem(capturar, registrador) -> None:
    captura = capturar()

    registrador.error(f"Falhou usando {CHAVE_FALSA} no header.")

    evento = captura.unico()
    assert CHAVE_FALSA not in evento["mensagem"]
    assert evento["mensagem"] == "Falhou usando *** no header."


@pytest.mark.parametrize(
    "segredo",
    [
        "sk-ant-api03-abcdefgh12345678",
        "sk_elevenlabs_1234567890abcdef",
        "EAAG1234567890abcdefghijKLMNOP",
        "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9",
    ],
)
def test_filtro_pega_os_formatos_dos_provedores(capturar, registrador, segredo) -> None:
    captura = capturar()

    registrador.warning("Cabeçalho: %s", segredo)

    assert segredo not in captura.unico()["mensagem"]


def test_mensagem_comum_passa_intacta(capturar, registrador) -> None:
    captura = capturar()

    registrador.info("Sessão %s encerrada por inatividade.", "s-1")

    assert captura.unico()["mensagem"] == "Sessão s-1 encerrada por inatividade."


# -------------------------------------------------------------- métricas de turno
def test_metricas_do_turno_registram_numeros(capturar) -> None:
    captura = capturar(LOGGER_METRICAS)

    with escopo_correlacao("turno-1"), medir_turno(usuario_id="u-1", sessao_id="s-1") as metricas:
        registrar_llm_no_turno(provedor="deepseek", tokens_entrada=120, tokens_saida=40)
        registrar_llm_no_turno(
            provedor="openai", tokens_entrada=200, tokens_saida=90, fallback=True
        )
        metricas.intencao = "conversar"
        metricas.registrar_saida(respostas=2, houve_correcao=True, em_audio=True)

    evento = captura.unico()
    assert evento["evento"] == "turno"
    assert evento["nivel"] == "INFO"
    assert evento[CAMPO_CORRELACAO] == "turno-1"
    assert evento["usuario_id"] == "u-1"
    assert evento["sessao_id"] == "s-1"
    assert evento["intencao"] == "conversar"
    assert evento["provedor"] == "openai"
    assert evento["houve_fallback"] is True
    assert evento["chamadas_llm"] == 2
    assert evento["tokens_entrada"] == 320
    assert evento["tokens_saida"] == 130
    assert evento["houve_correcao"] is True
    assert evento["resposta_em_audio"] is True
    assert evento["respostas"] == 2
    assert evento["duracao_ms"] >= 0


def test_metricas_nao_carregam_conteudo(capturar) -> None:
    """Nada no evento pode ser texto de mensagem, telefone ou token (RNF01)."""
    captura = capturar(LOGGER_METRICAS)

    with medir_turno(usuario_id="u-1", sessao_id="s-1", modo="reativo") as metricas:
        metricas.registrar_saida(respostas=1)

    evento = captura.unico()
    permitidos = {
        "instante",
        "nivel",
        "logger",
        "mensagem",
        "evento",
        "usuario_id",
        "sessao_id",
        "modo",
        "intencao",
        "provedor",
        "houve_fallback",
        "chamadas_llm",
        "tokens_entrada",
        "tokens_saida",
        "houve_correcao",
        "resposta_em_audio",
        "respostas",
        "duracao_ms",
        "erro",
    }
    assert set(evento) <= permitidos


def test_metricas_registram_erro_sem_engolir_a_excecao(capturar) -> None:
    captura = capturar(LOGGER_METRICAS)

    with pytest.raises(RuntimeError, match="grafo caiu"):
        with medir_turno(usuario_id="u-1"):
            raise RuntimeError("grafo caiu")

    evento = captura.unico()
    assert evento["erro"] == "RuntimeError"
    assert evento["nivel"] == "ERROR"


def test_fora_de_um_turno_as_anotacoes_sao_inofensivas(capturar) -> None:
    captura = capturar(LOGGER_METRICAS)

    assert metricas_atuais() is None
    registrar_llm_no_turno(provedor="openai", tokens_entrada=10)  # não deve explodir

    assert captura.linhas == []


async def test_turnos_concorrentes_nao_somam_metricas(capturar) -> None:
    captura = capturar(LOGGER_METRICAS)

    async def turno(aluno: str, tokens: int) -> None:
        with medir_turno(usuario_id=aluno):
            await asyncio.sleep(0)
            registrar_llm_no_turno(provedor="openai", tokens_entrada=tokens)
            await asyncio.sleep(0)

    await asyncio.gather(turno("u-1", 100), turno("u-2", 7))

    por_usuario = {e["usuario_id"]: e["tokens_entrada"] for e in captura.eventos}
    assert por_usuario == {"u-1": 100, "u-2": 7}


# -------------------------------------------------------------------- middleware
def app_de_teste() -> FastAPI:
    """App mínima com o middleware — as rotas reais não interessam aqui."""
    app = FastAPI()

    @app.get("/ping")
    async def ping() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/eco")
    async def eco() -> dict[str, str | None]:
        return {"correlacao": correlacao_atual()}

    @app.get("/explode")
    async def explode() -> dict[str, str]:
        raise RuntimeError("erro na rota")

    @app.get("/nao-existe-nada")
    async def proibido() -> dict[str, str]:
        raise HTTPException(status_code=403, detail="não pode")

    app.add_middleware(MiddlewareCorrelacao)
    return app


def test_middleware_registra_a_requisicao(capturar) -> None:
    captura = capturar(LOGGER_REQUISICOES)

    resposta = TestClient(app_de_teste()).get("/ping")

    assert resposta.status_code == 200
    evento = captura.unico()
    assert evento["evento"] == "requisicao"
    assert evento["metodo"] == "GET"
    assert evento["rota"] == "/ping"
    assert evento["status"] == 200
    assert evento["nivel"] == "INFO"
    assert 0 <= evento["duracao_ms"] < 10_000
    assert evento[CAMPO_CORRELACAO] == resposta.headers[HEADER_CORRELACAO]


def test_middleware_respeita_o_identificador_do_cliente(capturar) -> None:
    captura = capturar(LOGGER_REQUISICOES)

    resposta = TestClient(app_de_teste()).get("/eco", headers={HEADER_CORRELACAO: "req-do-cliente"})

    assert resposta.headers[HEADER_CORRELACAO] == "req-do-cliente"
    # A rota enxerga o mesmo identificador que o middleware abriu.
    assert resposta.json() == {"correlacao": "req-do-cliente"}
    assert captura.unico()[CAMPO_CORRELACAO] == "req-do-cliente"


def test_middleware_higieniza_identificador_malicioso(capturar) -> None:
    captura = capturar(LOGGER_REQUISICOES)

    resposta = TestClient(app_de_teste()).get(
        "/ping", headers={HEADER_CORRELACAO: "req-1 forjado nivel=ERROR"}
    )

    correlacao = captura.unico()[CAMPO_CORRELACAO]
    assert correlacao == "req-1forjadonivelERROR"
    assert resposta.headers[HEADER_CORRELACAO] == correlacao


def test_sem_identificador_do_cliente_o_middleware_gera_um(capturar) -> None:
    cliente = TestClient(app_de_teste())
    captura = capturar(LOGGER_REQUISICOES)

    primeira = cliente.get("/ping").headers[HEADER_CORRELACAO]
    segunda = cliente.get("/ping").headers[HEADER_CORRELACAO]

    assert primeira and segunda and primeira != segunda
    assert [e[CAMPO_CORRELACAO] for e in captura.eventos] == [primeira, segunda]


def test_middleware_nao_engole_excecao_da_rota(capturar) -> None:
    captura = capturar(LOGGER_REQUISICOES)

    with pytest.raises(RuntimeError, match="erro na rota"):
        TestClient(app_de_teste()).get("/explode")

    evento = captura.unico()
    assert evento["nivel"] == "ERROR"
    assert evento["excecao"] == "RuntimeError"
    assert evento["rota"] == "/explode"
    assert "duracao_ms" in evento


def test_middleware_nao_altera_a_resposta_da_rota(capturar) -> None:
    capturar(LOGGER_REQUISICOES)

    resposta = TestClient(app_de_teste()).get("/nao-existe-nada")

    assert resposta.status_code == 403
    assert resposta.json() == {"detail": "não pode"}


def test_erro_do_cliente_sai_como_aviso(capturar) -> None:
    captura = capturar(LOGGER_REQUISICOES)

    TestClient(app_de_teste()).get("/nao-existe-nada")

    assert captura.unico()["nivel"] == "WARNING"


def test_a_app_de_verdade_registra_o_middleware() -> None:
    """O ``main.py`` precisa ligar o middleware — sem isso, nada disso roda."""
    from app.main import create_app

    app = create_app()

    assert MiddlewareCorrelacao in [camada.cls for camada in app.user_middleware]


# ------------------------------------------------------------------- configuração
def eventos_de(saida: FluxoFalso, logger: str) -> list[dict[str, Any]]:
    """Eventos de um logger específico dentro do que foi escrito na saída."""
    linhas = (linha for linha in saida.getvalue().splitlines() if linha.strip())
    return [evento for evento in map(json.loads, linhas) if evento["logger"] == logger]


def test_configurar_logging_e_idempotente() -> None:
    """Chamar duas vezes troca o manipulador; não duplica a saída."""
    saida = FluxoFalso(terminal=False)

    configurar_logging(fluxo=saida, formato="json", adotar_uvicorn=False)
    configurar_logging(fluxo=saida, formato="json", adotar_uvicorn=False)

    logging.getLogger("app.teste").info("Evento único.", extra={"chave": "valor"})

    eventos = eventos_de(saida, "app.teste")
    assert len(eventos) == 1
    assert eventos[0]["chave"] == "valor"


def test_configuracao_anuncia_o_formato_escolhido() -> None:
    saida = FluxoFalso(terminal=False)

    configurar_logging(fluxo=saida, formato="json", nivel="DEBUG", adotar_uvicorn=False)

    anuncio = eventos_de(saida, "app.observabilidade")[0]
    assert anuncio["formato"] == "json"
    assert anuncio["nivel_minimo"] == "DEBUG"


def test_manipulador_configurado_redige_e_correlaciona() -> None:
    """A configuração de produção entrega as duas garantias juntas."""
    saida = FluxoFalso(terminal=False)
    configurar_logging(fluxo=saida, formato="json", adotar_uvicorn=False)

    with escopo_correlacao("turno-9"):
        logging.getLogger("app.teste").warning("Chave %s recusada.", CHAVE_FALSA)

    evento = eventos_de(saida, "app.teste")[0]
    assert evento[CAMPO_CORRELACAO] == "turno-9"
    assert CHAVE_FALSA not in saida.getvalue()


def test_configurar_logging_nao_remove_manipuladores_alheios() -> None:
    """O manipulador do pytest (e de quem mais estiver capturando) fica onde está."""
    raiz = logging.getLogger()
    alheio = Captura(FormatadorJSON())
    raiz.addHandler(alheio)

    configurar_logging(fluxo=FluxoFalso(terminal=False), formato="json", adotar_uvicorn=False)

    assert alheio in raiz.handlers
