"""Adaptador da API de chat completions da OpenAI (RNF02).

Fala HTTP direto com ``POST /v1/chat/completions`` usando ``httpx``: o SDK oficial é
dependência opcional e o formato de requisição/resposta é o mesmo adotado pela DeepSeek,
então a classe base :class:`ChatCompletionsProvider` atende os dois provedores.

Este módulo também guarda a infraestrutura compartilhada por todo o pacote
``app.llm.providers``: a redação da chave do aluno (:func:`redigir`), a extração do
detalhe de erro (:func:`detalhe_do_erro`) e a conferência de credencial
(:func:`conferir_credencial`, usada pelo dashboard antes de salvar um token).
"""

from __future__ import annotations

import re
from typing import Any, Final

import httpx

from app.llm.base import LLMError, Mensagem, Perfil, RespostaLLM, RespostaLLMVazia

BASE_OPENAI: Final = "https://api.openai.com/v1"

#: Listagem de modelos: chamada mais barata que existe na API (só metadados, não
#: consome cota de geração). É o que o dashboard usa para conferir a chave do aluno.


#: Perfil -> modelo. ``rapido`` é o modelo barato/veloz (classificar intenção, extrair
#: agendamento) e ``forte`` o mais capaz (detectar erro, responder, traduzir).
MODELOS_OPENAI: Final[dict[str, str]] = {
    "rapido": "gpt-4o-mini",
    "forte": "gpt-4o",
}

#: Timeout total da chamada HTTP, em segundos.
TIMEOUT_PADRAO: Final = 60.0

#: Timeout da conferência de credencial. Bem menor que ``TIMEOUT_PADRAO`` porque o
#: aluno espera na frente do formulário do dashboard: é melhor devolver "não deu para
#: conferir agora" em poucos segundos do que travar a tela por um minuto.
TIMEOUT_VALIDACAO: Final = 5.0

#: Tamanho máximo do detalhe de erro repassado ao roteador.
LIMITE_DETALHE: Final = 200

#: Status em que o provedor diz, sem ambiguidade, que a credencial não serve.
STATUS_CHAVE_RECUSADA: Final = frozenset({401, 403})

#: Formato aproximado de chaves de API (``sk-...``), redigido de qualquer mensagem de erro.
_SEGREDO = re.compile(r"sk-[A-Za-z0-9_-]{8,}")


class ChaveInvalida(LLMError):
    """O provedor **recusou** a credencial (HTTP 401/403).

    Subclasse de :class:`LLMError` de propósito: quem só quer saber que o provedor
    falhou (o roteador, por exemplo) continua funcionando sem mudança nenhuma. Quem
    precisa separar "a chave do aluno está errada" de "o provedor não respondeu"
    — a rota ``PUT /tokens/{provedor}`` — captura esta subclasse antes da base.
    """


def redigir(texto: str, api_key: str) -> str:
    """Remove a chave do aluno (e qualquer coisa com cara de chave) de um texto."""
    limpo = texto.replace(api_key, "***") if api_key else texto
    return _SEGREDO.sub("***", limpo)


def detalhe_do_erro(resposta: httpx.Response, api_key: str) -> str:
    """Extrai ``error.message`` de um corpo de erro, sempre sem a chave do aluno.

    Usado por todos os adaptadores do pacote: os três provedores de chat, o de
    embeddings e a conferência de credencial falam o mesmo formato de erro.
    """
    mensagem = ""
    try:
        corpo = resposta.json()
    except ValueError:
        corpo = None
    if isinstance(corpo, dict):
        erro = corpo.get("error")
        if isinstance(erro, dict):
            mensagem = str(erro.get("message") or erro.get("type") or "")
        elif isinstance(erro, str):
            mensagem = erro
    if not mensagem:
        mensagem = resposta.text or "sem detalhes"
    return redigir(mensagem, api_key)[:LIMITE_DETALHE]


async def conferir_credencial(
    nome: str,
    url: str,
    cabecalhos: dict[str, str],
    *,
    api_key: str,
    transport: httpx.AsyncBaseTransport | None = None,
    timeout: float = TIMEOUT_VALIDACAO,
) -> None:
    """Confere ``api_key`` com um ``GET`` de metadados e não devolve nada em caso de sucesso.

    Três desfechos, porque a API REST reage diferente a cada um:

    - **chave aceita** — retorna em silêncio;
    - **chave recusada** (401/403) — levanta :class:`ChaveInvalida`; o problema é do
      aluno e ele consegue corrigir;
    - **inconclusivo** (timeout, falha de rede, 5xx, 429, 402…) — levanta
      :class:`LLMError`. Não dá para acusar a chave: o provedor é que não respondeu.
    """
    if not api_key.strip():
        raise ChaveInvalida(nome, "chave vazia")

    try:
        async with httpx.AsyncClient(timeout=timeout, transport=transport) as cliente:
            resposta = await cliente.get(url, headers=cabecalhos)
    except httpx.TimeoutException as exc:
        raise LLMError(nome, f"tempo esgotado após {timeout:.0f}s ao conferir a chave") from exc
    except httpx.HTTPError as exc:
        raise LLMError(nome, f"falha de rede ao conferir a chave ({type(exc).__name__})") from exc

    if resposta.status_code in STATUS_CHAVE_RECUSADA:
        detalhe = detalhe_do_erro(resposta, api_key)
        raise ChaveInvalida(nome, f"HTTP {resposta.status_code}: {detalhe}")
    if resposta.status_code >= 400:
        detalhe = detalhe_do_erro(resposta, api_key)
        raise LLMError(nome, f"HTTP {resposta.status_code}: {detalhe}")


def inteiro(valor: object) -> int:
    """Converte contagem de tokens vinda do JSON para ``int``, tolerando ausência/lixo."""
    if isinstance(valor, bool):
        return 0
    if isinstance(valor, int):
        return valor
    if isinstance(valor, float):
        return int(valor)
    return 0


class ChatCompletionsProvider:
    """Base para provedores que expõem o formato ``/chat/completions`` da OpenAI.

    Subclasses só precisam trocar ``nome``, ``base_url`` e ``modelos``.
    """

    nome: str = "openai"
    #: Prefixo comum de ``/chat/completions`` e ``/models``.
    base_url: str = BASE_OPENAI
    modelos: dict[str, str] = MODELOS_OPENAI

    def __init__(
        self,
        *,
        modelos: dict[str, str] | None = None,
        base_url: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = TIMEOUT_PADRAO,
    ) -> None:
        """``transport`` existe para testes (``httpx.MockTransport``); em produção é ``None``.

        ``base_url`` existe porque o mesmo provedor pode atender em endereços
        diferentes conforme o tipo de conta — a Z.ai, por exemplo, separa o
        endpoint por token do endpoint da assinatura, e a Moonshot mantém
        domínios distintos por região. Um adaptador só cobre os dois casos.
        """
        if modelos is not None:
            self.modelos = modelos
        if base_url is not None:
            self.base_url = base_url
        self._transport = transport
        self._timeout = timeout

    @property
    def url(self) -> str:
        """Endpoint de geração."""
        return f"{self.base_url.rstrip('/')}/chat/completions"

    @property
    def url_modelos(self) -> str:
        """Endpoint de listagem — a chamada mais barata para conferir a chave."""
        return f"{self.base_url.rstrip('/')}/models"

    # ------------------------------------------------------------------ público
    async def validar_chave(self, api_key: str) -> None:
        """Confere a chave do aluno em ``GET /v1/models`` (RF06, SPEC-RF06 §7).

        Listar modelos é a chamada mais barata da API: devolve só metadados e não
        consome cota de geração. Retorna em silêncio quando a chave serve; levanta
        :class:`ChaveInvalida` quando o provedor a recusa e :class:`LLMError`
        quando não houve resposta conclusiva.
        """
        await conferir_credencial(
            self.nome,
            self.url_modelos,
            self._cabecalhos(api_key),
            api_key=api_key,
            transport=self._transport,
        )

    async def complete(
        self,
        mensagens: list[Mensagem],
        *,
        api_key: str,
        perfil: Perfil,
        json_mode: bool = False,
        temperatura: float = 0.4,
        max_tokens: int = 800,
    ) -> RespostaLLM:
        """Executa uma chat completion e devolve a resposta normalizada."""
        modelo = self.modelo_para(perfil)
        corpo: dict[str, Any] = {
            "model": modelo,
            "messages": [{"role": m.papel, "content": m.conteudo} for m in mensagens],
            "temperature": temperatura,
            "max_tokens": max_tokens,
        }
        if json_mode:
            corpo["response_format"] = {"type": "json_object"}

        dados = await self._postar(corpo, api_key=api_key)
        return self._normalizar(dados, modelo)

    def modelo_para(self, perfil: Perfil) -> str:
        """Resolve o modelo do perfil; ``embedding`` não é atendido por este adaptador."""
        modelo = self.modelos.get(perfil)
        if modelo is None:
            raise LLMError(self.nome, f"perfil '{perfil}' não tem modelo de chat mapeado")
        return modelo

    # ------------------------------------------------------------------ interno
    def _cabecalhos(self, api_key: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

    async def _postar(self, corpo: dict[str, Any], *, api_key: str) -> dict[str, Any]:
        """Faz o POST e devolve o JSON, traduzindo toda falha para ``LLMError``."""
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout, transport=self._transport
            ) as cliente:
                resposta = await cliente.post(
                    self.url, headers=self._cabecalhos(api_key), json=corpo
                )
        except httpx.TimeoutException as exc:
            raise LLMError(self.nome, f"tempo esgotado após {self._timeout:.0f}s") from exc
        except httpx.HTTPError as exc:
            raise LLMError(self.nome, f"falha de rede ({type(exc).__name__})") from exc

        if resposta.status_code >= 400:
            detalhe = self._detalhe_erro(resposta, api_key)
            raise LLMError(self.nome, f"HTTP {resposta.status_code}: {detalhe}")

        try:
            dados = resposta.json()
        except ValueError as exc:
            raise LLMError(self.nome, "resposta não é JSON válido") from exc
        if not isinstance(dados, dict):
            raise LLMError(self.nome, "resposta JSON em formato inesperado")
        return dados

    def _detalhe_erro(self, resposta: httpx.Response, api_key: str) -> str:
        """Extrai ``error.message`` do corpo de erro, sempre sem a chave do aluno."""
        return detalhe_do_erro(resposta, api_key)

    def _normalizar(self, dados: dict[str, Any], modelo: str) -> RespostaLLM:
        escolhas = dados.get("choices")
        if not isinstance(escolhas, list) or not escolhas:
            raise LLMError(self.nome, "resposta sem 'choices'")
        primeira = escolhas[0]
        primeira = primeira if isinstance(primeira, dict) else {}
        mensagem = primeira.get("message")
        conteudo = mensagem.get("content") if isinstance(mensagem, dict) else None
        if conteudo is None or (isinstance(conteudo, str) and not conteudo.strip()):
            raise RespostaLLMVazia(self.nome, "resposta sem conteúdo de texto")
        if not isinstance(conteudo, str):
            raise LLMError(self.nome, "resposta sem conteúdo de texto")

        uso = dados.get("usage")
        uso = uso if isinstance(uso, dict) else {}
        return RespostaLLM(
            texto=conteudo.strip(),
            provedor=self.nome,
            modelo=str(dados.get("model") or modelo),
            tokens_entrada=inteiro(uso.get("prompt_tokens")),
            tokens_saida=inteiro(uso.get("completion_tokens")),
            extras={"motivo_parada": primeira.get("finish_reason")},
        )


class OpenaiProvider(ChatCompletionsProvider):
    """Adaptador de chat completion para openai."""

    nome: str = "openai"
    base_url: str = BASE_OPENAI
    modelos: dict[str, str] = MODELOS_OPENAI
