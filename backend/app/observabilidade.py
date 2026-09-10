"""Observabilidade por logs estruturados (Fase 6 do roadmap).

O caminho escolhido é **log estruturado local**, sem serviço externo: uma linha
JSON por evento, correlacionada por turno de conversa, na saída de erro padrão.
Quem coleta (arquivo, ``docker logs``, journald) fica de fora da aplicação.

Peças, na ordem em que aparecem abaixo:

``escopo_correlacao``
    Amarra todos os eventos de um mesmo turno — do webhook à resposta enviada —
    a um identificador único. Sem isso, dois alunos conversando ao mesmo tempo
    produzem linhas intercaladas e impossíveis de seguir.
``FormatadorJSON`` / ``FormatadorLegivel``
    Uma linha JSON por evento (produção, coleta automatizada) ou uma linha
    legível por evento (terminal, durante o ``make dev``).
``FiltroSeguranca``
    Último anteparo: redige valores com cara de chave de API que escapem para
    dentro de uma mensagem.
``medir_turno`` / ``MetricasTurno``
    Um evento ao fim de cada turno com os números que interessam para a defesa:
    duração, provedor que respondeu, fallback, tokens, correção, áudio.
``MiddlewareCorrelacao``
    Abre o escopo por requisição HTTP, mede a duração e registra o resultado.

O que **nunca** entra em log
---------------------------

Este módulo é o guardião de uma regra do projeto (RNF01 e ``ARCHITECTURE.md``
§6): tokens de API do aluno, o conteúdo das mensagens trocadas — conversa
privada de aprendizado — e dados pessoais (telefone, e-mail, nome). Registre
identificadores (``usuario_id``, ``sessao_id``) e números (duração, tokens,
quantidade de respostas). :class:`FiltroSeguranca` existe como defesa em
profundidade, não como política: o certo é não logar.

Configuração por ambiente (não passa por ``config.py`` de propósito: logging
precisa subir antes de qualquer coisa, inclusive da leitura das configurações):

``AILANG_LOG_FORMATO``
    ``json``, ``legivel`` ou ``auto`` (padrão). Em ``auto``, decide pelo destino:
    terminal interativo → legível; qualquer outro (arquivo, pipe, container) → JSON.
``AILANG_LOG_NIVEL``
    Nível mínimo do log raiz (padrão ``INFO``).
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import time
import uuid
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import IO, Any, Final

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

# --------------------------------------------------------------------- constantes
#: Variáveis de ambiente lidas na configuração (ver docstring do módulo).
VAR_FORMATO: Final = "AILANG_LOG_FORMATO"
VAR_NIVEL: Final = "AILANG_LOG_NIVEL"

FORMATO_JSON: Final = "json"
FORMATO_LEGIVEL: Final = "legivel"
FORMATO_AUTO: Final = "auto"

#: Header de correlação aceito do cliente e devolvido na resposta.
HEADER_CORRELACAO: Final = "X-Request-ID"

#: Nome do campo de correlação nos eventos e no ``extra=`` do ``logging``.
CAMPO_CORRELACAO: Final = "correlacao_id"

#: Identificador vindo do cliente é truncado neste tamanho antes de entrar no log.
TAMANHO_MAXIMO_ID: Final = 64

#: Texto que substitui um segredo redigido (mesmo marcador usado em ``llm/providers``).
MARCADOR_REDIGIDO: Final = "***"

#: Loggers do uvicorn adotados pela nossa configuração (formato único na saída).
LOGGERS_UVICORN: Final = ("uvicorn", "uvicorn.error", "uvicorn.access")

log = logging.getLogger(__name__)
#: Um evento por requisição HTTP concluída.
log_requisicoes = logging.getLogger(f"{__name__}.requisicao")
#: Um evento por turno de conversa concluído.
log_metricas = logging.getLogger(f"{__name__}.metricas")


# -------------------------------------------------------------------- correlação
_correlacao: ContextVar[str | None] = ContextVar("ailang_correlacao", default=None)

_ID_INVALIDO = re.compile(r"[^A-Za-z0-9._:-]")


def novo_id_correlacao() -> str:
    """Identificador curto e único para um turno/requisição."""
    return uuid.uuid4().hex[:16]


def normalizar_id(valor: str | None) -> str | None:
    """Higieniza um identificador vindo de fora (header do cliente).

    O valor entra em toda linha de log, então caracteres de controle — uma quebra
    de linha, por exemplo — permitiriam forjar eventos inteiros. Sobram letras,
    dígitos e ``. _ : -``, truncados em :data:`TAMANHO_MAXIMO_ID`.
    """
    if not valor:
        return None
    limpo = _ID_INVALIDO.sub("", valor.strip())[:TAMANHO_MAXIMO_ID]
    return limpo or None


def correlacao_atual() -> str | None:
    """Identificador do escopo aberto, ou ``None`` fora de qualquer escopo.

    Fora de escopo é situação normal e esperada: jobs do scheduler e código de
    inicialização registram eventos sem correlação alguma.
    """
    return _correlacao.get()


@contextmanager
def escopo_correlacao(identificador: str | None = None) -> Iterator[str]:
    """Marca tudo o que for registrado dentro do bloco com um mesmo identificador.

    ``identificador`` ausente gera um novo. O valor anterior é restaurado na
    saída (``ContextVar.reset``), então escopos aninhados ou em sequência não
    vazam um para o outro.

    Como o estado vive em :class:`~contextvars.ContextVar`, cada tarefa asyncio
    enxerga a própria cópia: dois alunos atendidos ao mesmo tempo não misturam
    identificadores, e o valor sobrevive a qualquer ``await`` dentro do bloco.

    >>> with escopo_correlacao() as cid:
    ...     log.info("qualquer evento daqui sai marcado com %s", cid)
    """
    valor = normalizar_id(identificador) or novo_id_correlacao()
    token = _correlacao.set(valor)
    try:
        yield valor
    finally:
        _correlacao.reset(token)


# ------------------------------------------------------------------- formatação
#: Atributos que o próprio ``logging`` põe no registro — tudo o que sobra veio do
#: ``extra=`` do chamador e vira campo do evento.
_RESERVADOS: Final[frozenset[str]] = frozenset(
    {
        "args",
        "asctime",
        "created",
        "exc_info",
        "exc_text",
        "filename",
        "funcName",
        "levelname",
        "levelno",
        "lineno",
        "message",
        "module",
        "msecs",
        "msg",
        "name",
        "pathname",
        "process",
        "processName",
        "relativeCreated",
        "stack_info",
        "taskName",
        "thread",
        "threadName",
        CAMPO_CORRELACAO,
    }
)


def _extras(registro: logging.LogRecord) -> dict[str, Any]:
    """Campos que o chamador passou em ``extra={...}``."""
    return {
        chave: valor
        for chave, valor in registro.__dict__.items()
        if chave not in _RESERVADOS and not chave.startswith("_")
    }


def _correlacao_do_registro(registro: logging.LogRecord) -> str | None:
    """Correlação explícita no ``extra=`` ou, na falta dela, a do escopo aberto."""
    explicito = getattr(registro, CAMPO_CORRELACAO, None)
    if isinstance(explicito, str) and explicito:
        return explicito
    return correlacao_atual()


def _instante(registro: logging.LogRecord) -> str:
    """Instante do evento em ISO 8601, UTC, com milissegundos."""
    return datetime.fromtimestamp(registro.created, timezone.utc).isoformat(timespec="milliseconds")


class FormatadorJSON(logging.Formatter):
    """Um evento por linha, em JSON — o formato que uma ferramenta consome.

    Campos fixos: ``instante``, ``nivel``, ``logger`` e ``mensagem``. Junta-se a
    eles o ``correlacao_id`` do escopo (quando houver) e tudo o que o chamador
    passou em ``extra={...}``. Exceções viram ``excecao`` (o tipo) e
    ``traceback`` (o texto completo, escapado dentro da string JSON — o que
    mantém o evento em uma linha só e ainda parseável).
    """

    def format(self, registro: logging.LogRecord) -> str:
        dados: dict[str, Any] = {
            "instante": _instante(registro),
            "nivel": registro.levelname,
            "logger": registro.name,
            "mensagem": registro.getMessage(),
        }
        correlacao = _correlacao_do_registro(registro)
        if correlacao is not None:
            dados[CAMPO_CORRELACAO] = correlacao
        dados.update(_extras(registro))
        if registro.exc_info is not None:
            tipo = registro.exc_info[0]
            dados["excecao"] = getattr(tipo, "__name__", "Excecao")
            dados["traceback"] = self.formatException(registro.exc_info)
        elif registro.exc_text:
            dados["traceback"] = registro.exc_text
        if registro.stack_info:
            dados["pilha"] = self.formatStack(registro.stack_info)
        # ``default=str`` garante que um objeto qualquer no ``extra=`` não derrube
        # o log: vira texto em vez de estourar TypeError.
        return json.dumps(dados, ensure_ascii=False, default=str)


class FormatadorLegivel(logging.Formatter):
    """Uma linha por evento, para ler no terminal durante o ``make dev``.

    Mesmo conteúdo do :class:`FormatadorJSON`, em outra roupa::

        2026-09-10 15:00:00,123 INFO app...requisicao [8f3c1a] Requisição concluída. status=200
    """

    def format(self, registro: logging.LogRecord) -> str:
        partes = [self.formatTime(registro, self.datefmt), registro.levelname, registro.name]
        correlacao = _correlacao_do_registro(registro)
        if correlacao is not None:
            partes.append(f"[{correlacao}]")
        linha = f"{' '.join(partes)}: {registro.getMessage()}"
        extras = _extras(registro)
        if extras:
            linha += " " + " ".join(f"{chave}={valor}" for chave, valor in extras.items())
        if registro.exc_info is not None:
            linha += "\n" + self.formatException(registro.exc_info)
        elif registro.exc_text:
            linha += "\n" + registro.exc_text
        if registro.stack_info:
            linha += "\n" + self.formatStack(registro.stack_info)
        return linha


# ---------------------------------------------------------------------- segurança
#: Formatos de chave dos provedores usados pelo projeto: ``sk-...`` (OpenAI,
#: DeepSeek, Anthropic ``sk-ant-...``), ``sk_...`` (ElevenLabs) e o token de longa
#: duração da Meta (``EAA...``). Também pega um ``Bearer <valor>`` inteiro.
_SEGREDO = re.compile(
    r"(?:sk|pk|rk|xi)[-_][A-Za-z0-9_-]{8,}"
    r"|EAA[A-Za-z0-9]{20,}"
    r"|(?i:bearer)\s+[A-Za-z0-9._~+/=-]{12,}"
)

#: Peneira barata: só vale rodar a expressão regular se um destes trechos aparecer.
#: São comparações de substring em C, feitas sobre o texto cru (sem formatar o
#: registro), então uma linha comum sai daqui em alguns microssegundos.
#: ``earer`` cobre ``Bearer`` e ``bearer`` sem precisar de comparação sem caixa.
_PISTAS: Final = ("sk-", "sk_", "pk-", "pk_", "rk-", "rk_", "xi-", "xi_", "EAA", "earer")


def _suspeito(texto: str) -> bool:
    return any(pista in texto for pista in _PISTAS)


def _algum_suspeito(valores: Iterable[object]) -> bool:
    """Algum argumento do registro merece a expressão regular?"""
    return any(isinstance(valor, str) and _suspeito(valor) for valor in valores)


def redigir(texto: str) -> str:
    """Substitui trechos com cara de chave de API por :data:`MARCADOR_REDIGIDO`."""
    if not _suspeito(texto):
        return texto
    return _SEGREDO.sub(MARCADOR_REDIGIDO, texto)


class FiltroSeguranca(logging.Filter):
    """Redige segredos que tenham escapado para dentro de um evento.

    É defesa em profundidade, não a regra: nenhum ponto do sistema deveria
    registrar um token (RNF01). O filtro protege contra o descuido futuro — um
    ``log.warning("resposta: %s", corpo)`` acrescentado meses depois.

    Custo por linha: para cada pedaço de texto do registro, algumas buscas de
    substring; a expressão regular só roda quando uma delas casa. Registros sem
    nada suspeito saem intactos e sem alocação nova.

    O registro é alterado no lugar (``msg``/``args``), então a redação vale para
    todos os manipuladores — inclusive os que não são nossos.
    """

    def filter(self, registro: logging.LogRecord) -> bool:
        if isinstance(registro.msg, str) and _suspeito(registro.msg):
            registro.msg = _SEGREDO.sub(MARCADOR_REDIGIDO, registro.msg)
        args = registro.args
        if isinstance(args, tuple) and _algum_suspeito(args):
            registro.args = tuple(redigir(item) if isinstance(item, str) else item for item in args)
        elif isinstance(args, dict) and _algum_suspeito(args.values()):
            registro.args = {
                chave: (redigir(item) if isinstance(item, str) else item)
                for chave, item in args.items()
            }
        return True


# ------------------------------------------------------------------- configuração
#: Manipulador instalado por :func:`configurar_logging` — guardado para que uma
#: segunda chamada substitua o anterior em vez de duplicar a saída.
_manipulador: logging.Handler | None = None


def _nivel(valor: int | str | None) -> int:
    """Traduz ``"INFO"``/``20``/``None`` em um nível de logging válido."""
    if isinstance(valor, int):
        return valor
    nome = (valor or os.getenv(VAR_NIVEL) or "INFO").strip().upper()
    resolvido = getattr(logging, nome, None)
    return resolvido if isinstance(resolvido, int) else logging.INFO


def _e_terminal(fluxo: IO[str]) -> bool:
    """Saída é um terminal interativo? Fluxos exóticos podem nem responder."""
    try:
        return bool(fluxo.isatty())
    except (AttributeError, ValueError):
        return False


def escolher_formatador(formato: str | None, fluxo: IO[str]) -> logging.Formatter:
    """Decide entre JSON e legível.

    Em ``auto`` (o padrão), quem decide é o destino da saída: terminal
    interativo — o caso do ``make dev`` — pede o formato legível; qualquer outro
    destino (arquivo, pipe, container, systemd) é máquina lendo, e aí vale JSON.
    """
    escolhido = (formato or os.getenv(VAR_FORMATO) or FORMATO_AUTO).strip().lower()
    if escolhido == FORMATO_JSON:
        return FormatadorJSON()
    if escolhido == FORMATO_LEGIVEL:
        return FormatadorLegivel()
    return FormatadorLegivel() if _e_terminal(fluxo) else FormatadorJSON()


def configurar_logging(
    *,
    formato: str | None = None,
    nivel: int | str | None = None,
    fluxo: IO[str] | None = None,
    adotar_uvicorn: bool = True,
) -> logging.Handler:
    """Instala o manipulador do AILang no logger raiz. Devolve o manipulador.

    Substitui o ``logging.basicConfig`` do ``main.py``. É idempotente: chamar de
    novo troca o manipulador anterior pelo novo, sem duplicar linhas. Nenhum
    manipulador de terceiros é removido (o do pytest, por exemplo, continua no
    lugar), então configurar não atrapalha quem captura log.
    """
    global _manipulador
    destino = fluxo if fluxo is not None else sys.stderr
    formatador = escolher_formatador(formato, destino)
    nivel_efetivo = _nivel(nivel)

    manipulador = logging.StreamHandler(destino)
    manipulador.setFormatter(formatador)
    manipulador.addFilter(FiltroSeguranca())

    raiz = logging.getLogger()
    if _manipulador is not None:
        raiz.removeHandler(_manipulador)
    raiz.addHandler(manipulador)
    raiz.setLevel(nivel_efetivo)
    _manipulador = manipulador

    if adotar_uvicorn:
        _adotar_uvicorn()

    # Primeiro evento da aplicação: diz em que formato e em que nível o resto sairá.
    log.info(
        "Log estruturado ativo.",
        extra={
            "formato": FORMATO_JSON if isinstance(formatador, FormatadorJSON) else FORMATO_LEGIVEL,
            "nivel_minimo": logging.getLevelName(nivel_efetivo),
        },
    )
    return manipulador


def _adotar_uvicorn() -> None:
    """Faz os loggers do uvicorn saírem no nosso formato.

    O ``uvicorn.access`` fica em ``WARNING`` de propósito: ele registra a URL
    inteira, com query string — e é por query string que passa o
    ``hub.verify_token`` do handshake da Meta. :class:`MiddlewareCorrelacao` já
    registra cada requisição, com correlação e sem a query.
    """
    for nome in LOGGERS_UVICORN:
        logger = logging.getLogger(nome)
        logger.handlers.clear()
        logger.propagate = True
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)


# --------------------------------------------------------------- métricas de turno
@dataclass
class MetricasTurno:
    """Números de um turno de conversa — nunca o texto dele.

    Preenchida ao longo do turno (o roteador anota o provedor e os tokens, o
    grafo anota correção e formato da resposta) e registrada de uma vez só no
    fim, por :func:`medir_turno`.
    """

    usuario_id: str | None = None
    sessao_id: str | None = None
    modo: str | None = None
    intencao: str | None = None
    #: Provedor que efetivamente respondeu a última chamada.
    provedor: str | None = None
    #: Houve queda para o provedor seguinte em alguma chamada (RNF02).
    houve_fallback: bool = False
    chamadas_llm: int = 0
    tokens_entrada: int = 0
    tokens_saida: int = 0
    houve_correcao: bool = False
    resposta_em_audio: bool = False
    respostas: int = 0
    duracao_ms: float = 0.0
    #: Nome da exceção, quando o turno morreu no meio.
    erro: str | None = None

    def registrar_llm(
        self,
        *,
        provedor: str,
        tokens_entrada: int = 0,
        tokens_saida: int = 0,
        fallback: bool = False,
    ) -> None:
        """Anota uma chamada de LLM concluída."""
        self.chamadas_llm += 1
        self.provedor = provedor
        self.tokens_entrada += tokens_entrada
        self.tokens_saida += tokens_saida
        self.houve_fallback = self.houve_fallback or fallback

    def registrar_saida(
        self, *, respostas: int, houve_correcao: bool = False, em_audio: bool = False
    ) -> None:
        """Anota o que o turno produziu — a contagem, jamais o conteúdo."""
        self.respostas = respostas
        self.houve_correcao = houve_correcao
        self.resposta_em_audio = em_audio

    def como_campos(self) -> dict[str, Any]:
        """Campos do evento, sem os vazios."""
        campos: dict[str, Any] = {"evento": "turno"}
        for chave, valor in vars(self).items():
            if valor is not None:
                campos[chave] = valor
        return campos

    def emitir(self) -> None:
        """Registra o evento de fim de turno."""
        nivel = logging.ERROR if self.erro else logging.INFO
        log_metricas.log(nivel, "Turno concluído.", extra=self.como_campos())


_metricas: ContextVar[MetricasTurno | None] = ContextVar("ailang_metricas_turno", default=None)


def metricas_atuais() -> MetricasTurno | None:
    """Métricas do turno em andamento, ou ``None`` fora de um turno."""
    return _metricas.get()


def registrar_llm_no_turno(
    *,
    provedor: str,
    tokens_entrada: int = 0,
    tokens_saida: int = 0,
    fallback: bool = False,
) -> None:
    """Anota uma chamada de LLM no turno atual; sem turno aberto, não faz nada.

    Existe para o ponto de chamada (``llm/router.py``) não precisar carregar o
    objeto de métricas pela assinatura das funções nem checar ``None``.
    """
    atuais = _metricas.get()
    if atuais is not None:
        atuais.registrar_llm(
            provedor=provedor,
            tokens_entrada=tokens_entrada,
            tokens_saida=tokens_saida,
            fallback=fallback,
        )


@contextmanager
def medir_turno(
    *,
    usuario_id: str | None = None,
    sessao_id: str | None = None,
    modo: str | None = None,
) -> Iterator[MetricasTurno]:
    """Mede um turno e registra as métricas na saída do bloco.

    Devolve a :class:`MetricasTurno` para quem quiser completar os campos que só
    se conhecem no fim (intenção, respostas). Uma exceção no meio do turno é
    registrada como ``erro`` e continua subindo — este bloco não engole nada.
    """
    metricas = MetricasTurno(usuario_id=usuario_id, sessao_id=sessao_id, modo=modo)
    token = _metricas.set(metricas)
    inicio = time.perf_counter()
    try:
        yield metricas
    except Exception as exc:
        metricas.erro = type(exc).__name__
        raise
    finally:
        metricas.duracao_ms = _ms_desde(inicio)
        metricas.emitir()
        _metricas.reset(token)


def _ms_desde(inicio: float) -> float:
    return round((time.perf_counter() - inicio) * 1000, 2)


# ------------------------------------------------------------------- middleware
def _header_da_requisicao(scope: Scope, nome: str) -> str | None:
    """Lê um header do ``scope`` ASGI sem materializar a lista inteira."""
    alvo = nome.lower().encode("latin-1")
    cabecalhos: Iterable[tuple[bytes, bytes]] = scope.get("headers") or ()
    for chave, valor in cabecalhos:
        if chave == alvo:
            return valor.decode("latin-1", errors="replace")
    return None


class MiddlewareCorrelacao:
    """Abre o escopo de correlação de cada requisição e registra o resultado.

    Middleware ASGI puro (e não ``BaseHTTPMiddleware``) para não interferir no
    fluxo das rotas: a chamada segue direta, exceção nenhuma é engolida e o
    corpo da resposta não passa por buffer.

    O ``X-Request-ID`` que o cliente mandar é reaproveitado — depois de
    higienizado — para que o identificador atravesse serviços; sem ele, um novo é
    gerado. Nos dois casos o valor volta no mesmo header da resposta.

    O evento registrado tem método, rota, status e duração. **Não** tem query
    string: é por ela que passa o ``hub.verify_token`` do handshake da Meta.
    """

    def __init__(self, app: ASGIApp, *, header: str = HEADER_CORRELACAO) -> None:
        self.app = app
        self.header = header

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        correlacao = (
            normalizar_id(_header_da_requisicao(scope, self.header)) or novo_id_correlacao()
        )
        inicio = time.perf_counter()
        status: int | None = None
        duracao_ms: float | None = None

        async def enviar(mensagem: Message) -> None:
            nonlocal status, duracao_ms
            if mensagem.get("type") == "http.response.start":
                status = int(mensagem.get("status", 0))
                # Medido aqui, e não no fim: uma rota pode ter deixado trabalho em
                # ``BackgroundTasks`` (o webhook deixa), e esse tempo não é latência
                # do aluno esperando a resposta.
                duracao_ms = _ms_desde(inicio)
                mensagem.setdefault("headers", [])
                MutableHeaders(scope=mensagem).setdefault(self.header, correlacao)
            await send(mensagem)

        with escopo_correlacao(correlacao):
            try:
                await self.app(scope, receive, enviar)
            except Exception:
                log_requisicoes.exception(
                    "Requisição falhou.",
                    extra=self._campos(scope, status, duracao_ms or _ms_desde(inicio)),
                )
                raise
            campos = self._campos(scope, status, duracao_ms or _ms_desde(inicio))
            log_requisicoes.log(_nivel_do_status(status), "Requisição concluída.", extra=campos)

    def _campos(self, scope: Scope, status: int | None, duracao_ms: float) -> dict[str, Any]:
        campos: dict[str, Any] = {
            "evento": "requisicao",
            "metodo": scope.get("method", ""),
            "rota": scope.get("path", ""),
            "duracao_ms": duracao_ms,
        }
        if status is not None:
            campos["status"] = status
        return campos


def _nivel_do_status(status: int | None) -> int:
    """5xx é erro nosso; 4xx é aviso; o resto é rotina."""
    if status is None or status >= 500:
        return logging.ERROR
    return logging.WARNING if status >= 400 else logging.INFO
