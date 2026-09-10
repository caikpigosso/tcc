"""Adaptadores de provedores de LLM (RNF02).

Nenhum teste toca a rede: todos injetam um ``httpx.MockTransport`` no adaptador.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest

from app.config import Settings
from app.llm import (
    AnthropicProvider,
    DeepseekProvider,
    EmbeddingProvider,
    LLMError,
    LLMProvider,
    LLMRouter,
    Mensagem,
    OpenaiEmbeddingProvider,
    OpenaiProvider,
    provedores_padrao,
)
from app.llm.providers import ChaveInvalida
from app.llm.providers.anthropic_provider import extrair_objeto_json
from app.llm.providers.glm_provider import BASE_GLM, GlmProvider
from app.llm.providers.kimi_provider import BASE_KIMI, KimiProvider

CHAVE = "sk-teste-super-secreta-1234567890"
CHAVE_ANTHROPIC = "sk-ant-teste-super-secreta-1234567890"

CONVERSA = [
    Mensagem("system", "Você é um tutor de inglês."),
    Mensagem("user", "How are you?"),
]


# --------------------------------------------------------------------- dublês
@dataclass
class Servidor:
    """Servidor HTTP falso: registra as requisições e devolve o que foi roteirizado."""

    transport: httpx.MockTransport = field(init=False)
    requisicoes: list[httpx.Request] = field(default_factory=list, init=False)
    status: int = 200
    corpo: dict[str, Any] | None = None
    texto: str = ""
    excecao: Exception | None = None

    def __post_init__(self) -> None:
        self.transport = httpx.MockTransport(self._responder)

    def _responder(self, requisicao: httpx.Request) -> httpx.Response:
        self.requisicoes.append(requisicao)
        if self.excecao is not None:
            raise self.excecao
        if self.corpo is not None:
            return httpx.Response(self.status, json=self.corpo)
        return httpx.Response(self.status, text=self.texto)

    @property
    def enviado(self) -> dict[str, Any]:
        """Corpo JSON da última requisição."""
        dados: dict[str, Any] = json.loads(self.requisicoes[-1].content)
        return dados

    @property
    def cabecalhos(self) -> httpx.Headers:
        return self.requisicoes[-1].headers


def corpo_openai(texto: str = "I am fine, thanks!") -> dict[str, Any]:
    return {
        "id": "chatcmpl-1",
        "model": "gpt-4o-2024-08-06",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": texto},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 31, "completion_tokens": 7, "total_tokens": 38},
    }


def corpo_deepseek(texto: str = "I am fine, thanks!") -> dict[str, Any]:
    dados = corpo_openai(texto)
    dados["model"] = "deepseek-chat"
    return dados


#: Identificadores fictícios: com transporte falso o valor é opaco, e o que os
#: testes precisam provar é o mapeamento perfil -> modelo, não o nome do modelo.
MODELOS_ANTHROPIC_TESTE = {"rapido": "modelo-rapido", "forte": "modelo-forte"}


def corpo_anthropic(texto: str = "I am fine, thanks!") -> dict[str, Any]:
    return {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": MODELOS_ANTHROPIC_TESTE["forte"],
        "content": [{"type": "text", "text": texto}],
        "stop_reason": "end_turn",
        "usage": {"input_tokens": 31, "output_tokens": 7},
    }


def vetor(valor: float, dimensoes: int = 1536) -> list[float]:
    return [valor] * dimensoes


# ------------------------------------------------------------------- sucesso
async def test_openai_resposta_ok() -> None:
    servidor = Servidor(corpo=corpo_openai())
    provedor = OpenaiProvider(transport=servidor.transport)

    resposta = await provedor.complete(CONVERSA, api_key=CHAVE, perfil="forte")

    assert resposta.texto == "I am fine, thanks!"
    assert resposta.provedor == "openai"
    assert resposta.modelo == "gpt-4o-2024-08-06"
    assert (resposta.tokens_entrada, resposta.tokens_saida) == (31, 7)
    assert resposta.extras["motivo_parada"] == "stop"

    assert str(servidor.requisicoes[-1].url) == "https://api.openai.com/v1/chat/completions"
    assert servidor.cabecalhos["authorization"] == f"Bearer {CHAVE}"
    enviado = servidor.enviado
    assert enviado["model"] == "gpt-4o"
    assert enviado["max_tokens"] == 800
    assert enviado["temperature"] == 0.4
    assert enviado["messages"] == [
        {"role": "system", "content": "Você é um tutor de inglês."},
        {"role": "user", "content": "How are you?"},
    ]
    assert "response_format" not in enviado


async def test_openai_perfil_rapido_usa_modelo_barato() -> None:
    servidor = Servidor(corpo=corpo_openai())
    provedor = OpenaiProvider(transport=servidor.transport)

    await provedor.complete(CONVERSA, api_key=CHAVE, perfil="rapido", max_tokens=120)

    assert servidor.enviado["model"] == "gpt-4o-mini"
    assert servidor.enviado["max_tokens"] == 120


async def test_openai_json_mode_envia_response_format() -> None:
    servidor = Servidor(corpo=corpo_openai('{"tem_erro": false}'))
    provedor = OpenaiProvider(transport=servidor.transport)

    resposta = await provedor.complete(CONVERSA, api_key=CHAVE, perfil="rapido", json_mode=True)

    assert servidor.enviado["response_format"] == {"type": "json_object"}
    assert json.loads(resposta.texto) == {"tem_erro": False}


async def test_deepseek_resposta_ok() -> None:
    servidor = Servidor(corpo=corpo_deepseek())
    provedor = DeepseekProvider(transport=servidor.transport)

    resposta = await provedor.complete(CONVERSA, api_key=CHAVE, perfil="forte")

    assert resposta.provedor == "deepseek"
    assert resposta.modelo == "deepseek-chat"
    assert resposta.texto == "I am fine, thanks!"
    assert (resposta.tokens_entrada, resposta.tokens_saida) == (31, 7)
    assert str(servidor.requisicoes[-1].url) == "https://api.deepseek.com/v1/chat/completions"
    assert servidor.enviado["model"] == "deepseek-chat"


async def test_anthropic_resposta_ok() -> None:
    servidor = Servidor(corpo=corpo_anthropic())
    provedor = AnthropicProvider(modelos=MODELOS_ANTHROPIC_TESTE, transport=servidor.transport)

    resposta = await provedor.complete(CONVERSA, api_key=CHAVE_ANTHROPIC, perfil="forte")

    assert resposta.texto == "I am fine, thanks!"
    assert resposta.provedor == "anthropic"
    assert resposta.modelo == MODELOS_ANTHROPIC_TESTE["forte"]
    assert (resposta.tokens_entrada, resposta.tokens_saida) == (31, 7)
    assert resposta.extras["motivo_parada"] == "end_turn"

    assert str(servidor.requisicoes[-1].url) == "https://api.anthropic.com/v1/messages"
    assert servidor.cabecalhos["x-api-key"] == CHAVE_ANTHROPIC
    assert servidor.cabecalhos["anthropic-version"] == "2023-06-01"
    assert "authorization" not in servidor.cabecalhos


async def test_anthropic_system_sai_do_array_e_vai_para_o_topo() -> None:
    servidor = Servidor(corpo=corpo_anthropic())
    provedor = AnthropicProvider(modelos=MODELOS_ANTHROPIC_TESTE, transport=servidor.transport)

    await provedor.complete(
        [Mensagem("system", "Regra A"), Mensagem("system", "Regra B"), Mensagem("user", "oi")],
        api_key=CHAVE_ANTHROPIC,
        perfil="rapido",
    )

    enviado = servidor.enviado
    assert enviado["system"] == "Regra A\n\nRegra B"
    assert enviado["messages"] == [{"role": "user", "content": "oi"}]
    assert all(m["role"] != "system" for m in enviado["messages"])
    assert enviado["max_tokens"] == 800  # obrigatório nesta API
    assert enviado["model"] == MODELOS_ANTHROPIC_TESTE["rapido"]


async def test_anthropic_sem_mensagem_de_usuario_vira_erro() -> None:
    servidor = Servidor(corpo=corpo_anthropic())
    provedor = AnthropicProvider(modelos=MODELOS_ANTHROPIC_TESTE, transport=servidor.transport)

    with pytest.raises(LLMError):
        await provedor.complete(
            [Mensagem("system", "só regra")], api_key=CHAVE_ANTHROPIC, perfil="forte"
        )
    assert servidor.requisicoes == []


async def test_anthropic_json_mode_instrui_e_devolve_json_puro() -> None:
    ruidoso = (
        'Claro! Aqui está:\n```json\n{"tem_erro": true, "trecho": "how are you"}\n```\nAbraço!'
    )
    servidor = Servidor(corpo=corpo_anthropic(ruidoso))
    provedor = AnthropicProvider(modelos=MODELOS_ANTHROPIC_TESTE, transport=servidor.transport)

    resposta = await provedor.complete(
        CONVERSA, api_key=CHAVE_ANTHROPIC, perfil="forte", json_mode=True
    )

    assert json.loads(resposta.texto) == {"tem_erro": True, "trecho": "how are you"}
    assert "JSON" in servidor.enviado["system"]


async def test_anthropic_json_mode_sem_json_vira_erro() -> None:
    servidor = Servidor(corpo=corpo_anthropic("Desculpe, não entendi."))
    provedor = AnthropicProvider(modelos=MODELOS_ANTHROPIC_TESTE, transport=servidor.transport)

    with pytest.raises(LLMError):
        await provedor.complete(CONVERSA, api_key=CHAVE_ANTHROPIC, perfil="forte", json_mode=True)


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ('{"a": 1}', '{"a": 1}'),
        ('lixo {"a": {"b": 2}} lixo', '{"a": {"b": 2}}'),
        ('{"a": "chave } falsa"} resto', '{"a": "chave } falsa"}'),
        ('{"a": "aspas \\" escapadas"}', '{"a": "aspas \\" escapadas"}'),
        ("sem json", None),
        ('{"incompleto": ', None),
    ],
)
def test_extrair_objeto_json(texto: str, esperado: str | None) -> None:
    assert extrair_objeto_json(texto) == esperado


async def test_temperatura_da_anthropic_fica_no_intervalo_aceito() -> None:
    servidor = Servidor(corpo=corpo_anthropic())
    provedor = AnthropicProvider(modelos=MODELOS_ANTHROPIC_TESTE, transport=servidor.transport)

    await provedor.complete(CONVERSA, api_key=CHAVE_ANTHROPIC, perfil="forte", temperatura=1.8)

    assert servidor.enviado["temperature"] == 1.0


# --------------------------------------------------------------------- falhas
def _adaptadores(servidor: Servidor) -> list[tuple[LLMProvider, str]]:
    return [
        (OpenaiProvider(transport=servidor.transport), CHAVE),
        (DeepseekProvider(transport=servidor.transport), CHAVE),
        (
            AnthropicProvider(modelos=MODELOS_ANTHROPIC_TESTE, transport=servidor.transport),
            CHAVE_ANTHROPIC,
        ),
    ]


@pytest.mark.parametrize("indice", [0, 1, 2])
async def test_http_401_vira_llmerror_sem_vazar_a_chave(indice: int) -> None:
    servidor = Servidor(status=401)
    provedor, chave = _adaptadores(servidor)[indice]
    # A API de verdade ecoa parte da chave na mensagem de erro; o adaptador precisa redigir.
    servidor.corpo = {
        "error": {"type": "authentication_error", "message": f"Invalid API key: {chave}"}
    }

    with pytest.raises(LLMError) as exc:
        await provedor.complete(CONVERSA, api_key=chave, perfil="forte")

    mensagem = str(exc.value)
    assert chave not in mensagem
    assert "***" in mensagem
    assert "401" in mensagem
    assert provedor.nome in mensagem


@pytest.mark.parametrize("indice", [0, 1, 2])
async def test_http_500_vira_llmerror(indice: int) -> None:
    servidor = Servidor(status=500, texto="upstream boom")
    provedor, chave = _adaptadores(servidor)[indice]

    with pytest.raises(LLMError) as exc:
        await provedor.complete(CONVERSA, api_key=chave, perfil="forte")

    assert "500" in str(exc.value)
    assert chave not in str(exc.value)


@pytest.mark.parametrize("indice", [0, 1, 2])
async def test_timeout_vira_llmerror(indice: int) -> None:
    servidor = Servidor(excecao=httpx.ConnectTimeout("estourou"))
    provedor, chave = _adaptadores(servidor)[indice]

    with pytest.raises(LLMError) as exc:
        await provedor.complete(CONVERSA, api_key=chave, perfil="forte")

    assert "tempo esgotado" in str(exc.value)


@pytest.mark.parametrize("indice", [0, 1, 2])
async def test_erro_de_rede_vira_llmerror(indice: int) -> None:
    servidor = Servidor(excecao=httpx.ConnectError("dns falhou"))
    provedor, chave = _adaptadores(servidor)[indice]

    with pytest.raises(LLMError) as exc:
        await provedor.complete(CONVERSA, api_key=chave, perfil="forte")

    assert "rede" in str(exc.value)


@pytest.mark.parametrize("indice", [0, 1, 2])
async def test_resposta_malformada_vira_llmerror(indice: int) -> None:
    servidor = Servidor(corpo={"resultado": "inesperado"})
    provedor, chave = _adaptadores(servidor)[indice]

    with pytest.raises(LLMError):
        await provedor.complete(CONVERSA, api_key=chave, perfil="forte")


@pytest.mark.parametrize("indice", [0, 1, 2])
async def test_corpo_nao_json_vira_llmerror(indice: int) -> None:
    servidor = Servidor(texto="<html>gateway</html>")
    provedor, chave = _adaptadores(servidor)[indice]

    with pytest.raises(LLMError):
        await provedor.complete(CONVERSA, api_key=chave, perfil="forte")


@pytest.mark.parametrize("indice", [0, 1, 2])
async def test_perfil_embedding_nao_e_atendido_por_chat(indice: int) -> None:
    servidor = Servidor(corpo=corpo_openai())
    provedor, chave = _adaptadores(servidor)[indice]

    with pytest.raises(LLMError):
        await provedor.complete(CONVERSA, api_key=chave, perfil="embedding")
    assert servidor.requisicoes == []


# ----------------------------------------------------------------- embeddings
async def test_embeddings_respeitam_a_ordem_da_entrada() -> None:
    servidor = Servidor(
        corpo={
            "object": "list",
            "model": "text-embedding-3-small",
            # A API devolve um campo "index"; a ordem de chegada não é garantida.
            "data": [
                {"object": "embedding", "index": 2, "embedding": vetor(2.0)},
                {"object": "embedding", "index": 0, "embedding": vetor(0.0)},
                {"object": "embedding", "index": 1, "embedding": vetor(1.0)},
            ],
            "usage": {"prompt_tokens": 9, "total_tokens": 9},
        }
    )
    provedor = OpenaiEmbeddingProvider(transport=servidor.transport)

    vetores = await provedor.embed(["um", "dois", "três"], api_key=CHAVE)

    assert [v[0] for v in vetores] == [0.0, 1.0, 2.0]
    assert all(len(v) == 1536 for v in vetores)
    assert provedor.dimensoes == 1536
    assert str(servidor.requisicoes[-1].url) == "https://api.openai.com/v1/embeddings"
    enviado = servidor.enviado
    assert enviado["model"] == "text-embedding-3-small"
    assert enviado["input"] == ["um", "dois", "três"]


async def test_embeddings_lista_vazia_nao_chama_a_api() -> None:
    servidor = Servidor(corpo={"data": []})
    provedor = OpenaiEmbeddingProvider(transport=servidor.transport)

    assert await provedor.embed([], api_key=CHAVE) == []
    assert servidor.requisicoes == []


async def test_embeddings_quantidade_divergente_vira_llmerror() -> None:
    servidor = Servidor(
        corpo={"data": [{"object": "embedding", "index": 0, "embedding": vetor(0.0)}]}
    )
    provedor = OpenaiEmbeddingProvider(transport=servidor.transport)

    with pytest.raises(LLMError):
        await provedor.embed(["um", "dois"], api_key=CHAVE)


async def test_embeddings_dimensao_errada_vira_llmerror() -> None:
    servidor = Servidor(
        corpo={"data": [{"object": "embedding", "index": 0, "embedding": vetor(0.0, 8)}]}
    )
    provedor = OpenaiEmbeddingProvider(transport=servidor.transport)

    with pytest.raises(LLMError):
        await provedor.embed(["um"], api_key=CHAVE)


async def test_embeddings_401_nao_vaza_a_chave() -> None:
    servidor = Servidor(status=401, corpo={"error": {"message": f"Bad key {CHAVE}"}})
    provedor = OpenaiEmbeddingProvider(transport=servidor.transport)

    with pytest.raises(LLMError) as exc:
        await provedor.embed(["um"], api_key=CHAVE)

    assert CHAVE not in str(exc.value)
    assert "401" in str(exc.value)


async def test_embeddings_timeout_vira_llmerror() -> None:
    servidor = Servidor(excecao=httpx.ReadTimeout("estourou"))
    provedor = OpenaiEmbeddingProvider(transport=servidor.transport)

    with pytest.raises(LLMError):
        await provedor.embed(["um"], api_key=CHAVE)


# -------------------------------------------------------------- integração
def test_adaptadores_satisfazem_os_contratos() -> None:
    assert isinstance(OpenaiProvider(), LLMProvider)
    assert isinstance(AnthropicProvider(modelos=MODELOS_ANTHROPIC_TESTE), LLMProvider)
    assert isinstance(DeepseekProvider(), LLMProvider)
    assert isinstance(OpenaiEmbeddingProvider(), EmbeddingProvider)


def test_provedores_padrao_monta_o_mapa_do_roteador() -> None:
    """Com todos os modelos configurados, os três adaptadores entram."""
    settings = Settings(
        _env_file=None,
        ANTHROPIC_MODELO_RAPIDO="modelo-rapido",
        ANTHROPIC_MODELO_FORTE="modelo-forte",
        GLM_MODELO_RAPIDO="glm-rapido",
        GLM_MODELO_FORTE="glm-forte",
    )
    mapa = provedores_padrao(settings)

    assert sorted(mapa) == ["anthropic", "deepseek", "glm", "kimi", "openai"]
    assert all(nome == adaptador.nome for nome, adaptador in mapa.items())
    assert mapa["anthropic"].modelos == {"rapido": "modelo-rapido", "forte": "modelo-forte"}


def test_provedor_sem_modelo_configurado_fica_de_fora() -> None:
    """Sem modelo, o provedor não vira candidato.

    Pedir uma geração sem dizer qual modelo usar renderia um erro do servidor no
    meio da conversa do aluno. Ficando de fora, o roteador simplesmente segue
    para o próximo provedor, pelo caminho que já existe.
    """
    settings = Settings(_env_file=None)  # ANTHROPIC_MODELO_* e GLM_MODELO_* em branco

    mapa = provedores_padrao(settings)

    assert "anthropic" not in mapa
    assert "glm" not in mapa
    assert sorted(mapa) == ["deepseek", "kimi", "openai"]


async def test_roteador_faz_fallback_com_adaptadores_reais() -> None:
    fora_do_ar = Servidor(status=503, texto="indisponível")
    saudavel = Servidor(corpo=corpo_openai("fallback ok"))
    roteador = LLMRouter(
        {
            "anthropic": AnthropicProvider(
                modelos=MODELOS_ANTHROPIC_TESTE, transport=fora_do_ar.transport
            ),
            "openai": OpenaiProvider(transport=saudavel.transport),
        },
        {"anthropic": CHAVE_ANTHROPIC, "openai": CHAVE},
        preferencia_rapido=["openai"],
        preferencia_forte=["anthropic", "openai"],
    )

    resposta = await roteador.complete(CONVERSA, perfil="forte")

    assert resposta.texto == "fallback ok"
    assert resposta.provedor == "openai"
    assert len(fora_do_ar.requisicoes) == 1


def test_timeout_padrao_e_configuravel() -> None:
    fabricas: list[Callable[..., Any]] = [
        OpenaiProvider,
        DeepseekProvider,
        AnthropicProvider,
        OpenaiEmbeddingProvider,
    ]
    for fabrica in fabricas:
        assert fabrica(timeout=5.0)._timeout == 5.0
        assert fabrica()._transport is None


# ------------------------------------------------------- Kimi e GLM (compatíveis)
MODELOS_TESTE = {"rapido": "modelo-rapido", "forte": "modelo-forte"}


@pytest.mark.parametrize(
    ("classe", "nome", "base"),
    [
        (KimiProvider, "kimi", BASE_KIMI),
        (GlmProvider, "glm", BASE_GLM),
    ],
)
async def test_provedor_compativel_fala_o_formato_da_openai(classe, nome, base) -> None:  # noqa: ANN001
    """Kimi e GLM publicam o mesmo contrato do ``/chat/completions`` da OpenAI."""
    servidor = Servidor(corpo=corpo_openai("tudo certo"))
    provedor = classe(modelos=MODELOS_TESTE, transport=servidor.transport)

    resposta = await provedor.complete(CONVERSA, api_key=CHAVE, perfil="forte")

    assert resposta.texto == "tudo certo"
    assert resposta.provedor == nome
    assert str(servidor.requisicoes[-1].url) == f"{base}/chat/completions"
    assert servidor.cabecalhos["authorization"] == f"Bearer {CHAVE}"
    assert servidor.enviado["model"] == "modelo-forte"


@pytest.mark.parametrize("classe", [KimiProvider, GlmProvider])
async def test_provedor_compativel_respeita_base_url_configurada(classe) -> None:  # noqa: ANN001
    """O endereço muda com o tipo de conta: assinatura, cobrança por token, região.

    Apontar para o endpoint errado não gera erro de autenticação — a chave é
    aceita e o consumo só não sai da cota paga. Por isso o endereço é
    configurável e este teste garante que a configuração é de fato usada.
    """
    servidor = Servidor(corpo=corpo_openai("ok"))
    provedor = classe(
        modelos=MODELOS_TESTE,
        base_url="https://exemplo.test/api/coding/paas/v4",
        transport=servidor.transport,
    )

    await provedor.complete(CONVERSA, api_key=CHAVE, perfil="rapido")

    assert (
        str(servidor.requisicoes[-1].url)
        == "https://exemplo.test/api/coding/paas/v4/chat/completions"
    )
    assert provedor.url_modelos == "https://exemplo.test/api/coding/paas/v4/models"


@pytest.mark.parametrize("classe", [KimiProvider, GlmProvider])
async def test_provedor_compativel_recusa_chave_invalida(classe) -> None:  # noqa: ANN001
    servidor = Servidor(status=401, texto="unauthorized")
    provedor = classe(modelos=MODELOS_TESTE, transport=servidor.transport)

    with pytest.raises(ChaveInvalida) as exc:
        await provedor.validar_chave(CHAVE)

    assert CHAVE not in str(exc.value)


def test_kimi_e_glm_entram_no_mapa_quando_configurados() -> None:
    settings = Settings(
        _env_file=None,
        GLM_MODELO_RAPIDO="glm-rapido",
        GLM_MODELO_FORTE="glm-forte",
    )

    mapa = provedores_padrao(settings)

    assert "kimi" in mapa  # tem modelo padrão
    assert "glm" in mapa
    assert mapa["glm"].modelos == {"rapido": "glm-rapido", "forte": "glm-forte"}


def test_base_url_configurada_chega_ao_adaptador() -> None:
    settings = Settings(_env_file=None, KIMI_BASE_URL="https://api.moonshot.cn/v1")

    mapa = provedores_padrao(settings)

    assert mapa["kimi"].url == "https://api.moonshot.cn/v1/chat/completions"
