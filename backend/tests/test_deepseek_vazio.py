import json

import httpx
import pytest

from app.llm.base import LLMError, Mensagem
from app.llm.providers.deepseek_provider import DeepseekProvider
from app.llm.providers.openai_provider import OpenaiProvider


@pytest.mark.parametrize("vazio", [None, "", "   "])
async def test_json_vazio_deepseek_repete_uma_vez_e_preserva_contrato(vazio: str | None) -> None:
    requisicoes: list[httpx.Request] = []

    def responder(request: httpx.Request) -> httpx.Response:
        requisicoes.append(request)
        corpo = json.loads(request.content)
        conteudo = vazio if "response_format" in corpo else '```json\n{"segmentos": []}\n```'
        return httpx.Response(200, json={"choices": [{"message": {"content": conteudo}}]})

    provedor = DeepseekProvider(transport=httpx.MockTransport(responder))

    resposta = await provedor.complete(
        [Mensagem("user", "Return JSON")],
        api_key="fixture",
        perfil="forte",
        json_mode=True,
        temperatura=0.6,
        max_tokens=1800,
    )

    assert resposta.texto == '{"segmentos": []}'
    assert len(requisicoes) == 2
    original = json.loads(requisicoes[0].content)
    corpo = json.loads(requisicoes[1].content)
    assert original["response_format"] == {"type": "json_object"}
    assert "response_format" not in corpo
    assert corpo["model"] == original["model"]
    assert corpo["messages"][-1:] == original["messages"]
    assert corpo["max_tokens"] == 1800
    assert corpo["temperature"] == 0.6


@pytest.mark.parametrize("conteudo", ["texto sem objeto", '{"incompleto":', '{"erro": nope}'])
async def test_recuperacao_deepseek_recusa_resposta_sem_json_valido(conteudo: str) -> None:
    requisicoes: list[httpx.Request] = []

    def responder(request: httpx.Request) -> httpx.Response:
        requisicoes.append(request)
        texto = "" if len(requisicoes) == 1 else conteudo
        return httpx.Response(200, json={"choices": [{"message": {"content": texto}}]})

    provedor = DeepseekProvider(transport=httpx.MockTransport(responder))

    with pytest.raises(LLMError):
        await provedor.complete(
            [Mensagem("user", "Return JSON")], api_key="fixture", perfil="forte", json_mode=True
        )

    assert len(requisicoes) == 2


async def test_json_deepseek_persistentemente_vazio_para_apos_duas_tentativas() -> None:
    requisicoes: list[httpx.Request] = []

    def responder(request: httpx.Request) -> httpx.Response:
        requisicoes.append(request)
        return httpx.Response(200, json={"choices": [{"message": {"content": ""}}]})

    provedor = DeepseekProvider(transport=httpx.MockTransport(responder))

    with pytest.raises(LLMError):
        await provedor.complete(
            [Mensagem("user", "Return JSON")], api_key="fixture", perfil="forte", json_mode=True
        )

    assert len(requisicoes) == 2


@pytest.mark.parametrize("status", [401, 402, 429, 500])
async def test_deepseek_nao_repete_erro_http(status: int) -> None:
    requisicoes: list[httpx.Request] = []

    def responder(request: httpx.Request) -> httpx.Response:
        requisicoes.append(request)
        return httpx.Response(status, json={"error": {"message": "fixture"}})

    provedor = DeepseekProvider(transport=httpx.MockTransport(responder))

    with pytest.raises(LLMError):
        await provedor.complete(
            [Mensagem("user", "Return JSON")], api_key="fixture", perfil="forte", json_mode=True
        )

    assert len(requisicoes) == 1


@pytest.mark.parametrize("provider,json_mode", [(DeepseekProvider, False), (OpenaiProvider, True)])
async def test_retry_vazio_restrito_a_json_deepseek(
    provider: type[DeepseekProvider] | type[OpenaiProvider], json_mode: bool
) -> None:
    requisicoes: list[httpx.Request] = []

    def responder(request: httpx.Request) -> httpx.Response:
        requisicoes.append(request)
        return httpx.Response(200, json={"choices": [{"message": {"content": ""}}]})

    provedor = provider(transport=httpx.MockTransport(responder))

    with pytest.raises(LLMError):
        await provedor.complete(
            [Mensagem("user", "Return JSON")],
            api_key="fixture",
            perfil="forte",
            json_mode=json_mode,
        )

    assert len(requisicoes) == 1
