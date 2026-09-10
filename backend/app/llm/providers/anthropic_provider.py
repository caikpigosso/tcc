"""Adaptador da Messages API da Anthropic (RNF02).

Fala HTTP direto com ``POST /v1/messages`` usando ``httpx``. O formato difere bastante do
``/chat/completions``: autenticação por ``x-api-key`` + ``anthropic-version``, prompt de
sistema em campo próprio no topo do corpo, ``max_tokens`` obrigatório, texto em
``content[*].text`` e uso de tokens em ``usage.input_tokens``/``usage.output_tokens``.
Também não existe modo JSON nativo — ele é emulado por instrução + extração do objeto.
"""

from __future__ import annotations

import json
from typing import Any, Final

import httpx

from app.llm.base import LLMError, Mensagem, Perfil, RespostaLLM
from app.llm.providers.openai_provider import conferir_credencial, detalhe_do_erro

URL_ANTHROPIC: Final = "https://api.anthropic.com/v1/messages"

#: Listagem de modelos: só metadados, sem consumir cota de geração. É o que o
#: dashboard usa para conferir a chave do aluno antes de salvá-la.
URL_MODELOS_ANTHROPIC: Final = "https://api.anthropic.com/v1/models"

#: Versão da API exigida em todo request (header obrigatório).
VERSAO_API: Final = "2023-06-01"

#: Perfil -> modelo. Vem da configuração (``ANTHROPIC_MODELO_RAPIDO`` e
#: ``ANTHROPIC_MODELO_FORTE``): os identificadores da Anthropic mudam a cada
#: geração e não têm alias estável de "última versão", então fixá-los aqui
#: significaria editar código a cada troca. Sem configuração o adaptador nem
#: entra na lista de candidatos — ver ``provedores_padrao``.
MODELOS_ANTHROPIC: Final[dict[str, str]] = {}

#: Timeout total da chamada HTTP, em segundos.
TIMEOUT_PADRAO: Final = 60.0

#: Instrução acrescentada ao prompt de sistema quando ``json_mode=True``.
INSTRUCAO_JSON: Final = (
    "Responda exclusivamente com um único objeto JSON válido, "
    "sem texto antes ou depois e sem cercas de código."
)


def _inteiro(valor: object) -> int:
    """Converte contagem de tokens vinda do JSON para ``int``, tolerando ausência/lixo."""
    if isinstance(valor, bool):
        return 0
    if isinstance(valor, int):
        return valor
    if isinstance(valor, float):
        return int(valor)
    return 0


def extrair_objeto_json(texto: str) -> str | None:
    """Devolve o primeiro objeto JSON completo dentro de ``texto`` (ou ``None``).

    Percorre o texto contando chaves e ignorando as que estão dentro de strings, o que
    também resolve o caso da resposta vir embrulhada em cerca de código ou em um comentário.
    """
    inicio = texto.find("{")
    if inicio == -1:
        return None
    profundidade = 0
    em_string = False
    escapando = False
    for posicao in range(inicio, len(texto)):
        caractere = texto[posicao]
        if em_string:
            if escapando:
                escapando = False
            elif caractere == "\\":
                escapando = True
            elif caractere == '"':
                em_string = False
            continue
        if caractere == '"':
            em_string = True
        elif caractere == "{":
            profundidade += 1
        elif caractere == "}":
            profundidade -= 1
            if profundidade == 0:
                return texto[inicio : posicao + 1]
    return None


class AnthropicProvider:
    """Adaptador de chat completion para anthropic."""

    nome: str = "anthropic"
    url: str = URL_ANTHROPIC
    url_modelos: str = URL_MODELOS_ANTHROPIC
    modelos: dict[str, str] = MODELOS_ANTHROPIC

    def __init__(
        self,
        *,
        modelos: dict[str, str] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = TIMEOUT_PADRAO,
    ) -> None:
        """``transport`` existe para testes (``httpx.MockTransport``); em produção é ``None``."""
        if modelos is not None:
            self.modelos = modelos
        self._transport = transport
        self._timeout = timeout

    # ------------------------------------------------------------------ público
    async def validar_chave(self, api_key: str) -> None:
        """Confere a chave do aluno em ``GET /v1/models`` (RF06, SPEC-RF06 §7).

        Mesmos cabeçalhos da geração (``x-api-key`` + ``anthropic-version``), só que
        num endpoint de metadados: nenhum token de geração é gasto. Retorna em
        silêncio quando a chave serve; levanta :class:`ChaveInvalida` quando o
        provedor a recusa e :class:`LLMError` quando não houve resposta conclusiva.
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
        """Executa uma mensagem e devolve a resposta normalizada."""
        modelo = self.modelo_para(perfil)
        conversa = [
            {"role": m.papel, "content": m.conteudo} for m in mensagens if m.papel != "system"
        ]
        if not conversa:
            raise LLMError(self.nome, "nenhuma mensagem de usuário para enviar")

        corpo: dict[str, Any] = {
            "model": modelo,
            "max_tokens": max_tokens,  # obrigatório nesta API
            "messages": conversa,
            # A API aceita temperatura entre 0 e 1 (o dobro da escala da OpenAI).
            "temperature": min(max(temperatura, 0.0), 1.0),
        }
        sistema = self._prompt_de_sistema(mensagens, json_mode=json_mode)
        if sistema:
            corpo["system"] = sistema

        dados = await self._postar(corpo, api_key=api_key)
        return self._normalizar(dados, modelo, json_mode=json_mode)

    def modelo_para(self, perfil: Perfil) -> str:
        """Resolve o modelo do perfil; ``embedding`` não é atendido por este adaptador."""
        modelo = self.modelos.get(perfil)
        if modelo is None:
            raise LLMError(self.nome, f"perfil '{perfil}' não tem modelo de chat mapeado")
        return modelo

    # ------------------------------------------------------------------ interno
    def _prompt_de_sistema(self, mensagens: list[Mensagem], *, json_mode: bool) -> str:
        """Junta as mensagens ``system`` (que não entram no array) e a instrução de JSON."""
        partes = [m.conteudo.strip() for m in mensagens if m.papel == "system" and m.conteudo]
        if json_mode:
            partes.append(INSTRUCAO_JSON)
        return "\n\n".join(p for p in partes if p)

    def _cabecalhos(self, api_key: str) -> dict[str, str]:
        return {
            "x-api-key": api_key,
            "anthropic-version": VERSAO_API,
            "Content-Type": "application/json",
        }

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

    def _normalizar(self, dados: dict[str, Any], modelo: str, *, json_mode: bool) -> RespostaLLM:
        blocos = dados.get("content")
        if not isinstance(blocos, list):
            raise LLMError(self.nome, "resposta sem 'content'")
        texto = "".join(
            bloco["text"]
            for bloco in blocos
            if isinstance(bloco, dict) and bloco.get("type") == "text" and "text" in bloco
        ).strip()
        if not texto:
            raise LLMError(self.nome, "resposta sem blocos de texto")

        if json_mode:
            texto = self._somente_json(texto)

        uso = dados.get("usage")
        uso = uso if isinstance(uso, dict) else {}
        return RespostaLLM(
            texto=texto,
            provedor=self.nome,
            modelo=str(dados.get("model") or modelo),
            tokens_entrada=_inteiro(uso.get("input_tokens")),
            tokens_saida=_inteiro(uso.get("output_tokens")),
            extras={"motivo_parada": dados.get("stop_reason")},
        )

    def _somente_json(self, texto: str) -> str:
        """Reduz a resposta ao primeiro objeto JSON — os nós do grafo fazem ``json.loads``."""
        bruto = extrair_objeto_json(texto)
        if bruto is None:
            raise LLMError(self.nome, "resposta não continha objeto JSON")
        try:
            json.loads(bruto)
        except ValueError as exc:
            raise LLMError(self.nome, "objeto JSON da resposta é inválido") from exc
        return bruto
