import json

import httpx
import pytest

from app.agents import construir_grafo, estado_inicial
from app.agents.nodes.correction import detectar_erro, gerar_correcao
from app.agents.nodes.responder import _montar_mensagens, gerar_resposta
from app.agents.state import Correcao, Turno
from app.llm.providers.anthropic_provider import AnthropicProvider
from tests.conftest import LLMStub, config


@pytest.mark.parametrize(
    "resposta",
    [
        "[]",
        "null",
        "true",
        '"texto"',
        '{"tem_erro": "false", "trecho_corrigido": "wrong"}',
        '{"tem_erro": true, "trecho_corrigido": ["wrong"]}',
    ],
)
async def test_deteccao_malformada_nao_quebra_a_aula(resposta: str) -> None:
    estado = estado_inicial(
        usuario_id="u",
        sessao_id="s",
        idioma_alvo="en",
        idioma_materno="pt-BR",
        mensagem_texto="I like to travel",
    )
    saida = await detectar_erro(estado, config(llm=LLMStub([resposta])))
    assert saida == {"tem_erro": False, "correcoes": []}


@pytest.mark.parametrize("era_audio", [False, True])
async def test_transcricao_nao_e_evidencia_de_pronuncia(era_audio: bool) -> None:
    estado = estado_inicial(
        usuario_id="u",
        sessao_id="s",
        idioma_alvo="en",
        idioma_materno="pt-BR",
        mensagem_texto="I like to travel",
        mensagem_era_audio=era_audio,
    )
    llm = LLMStub(
        [{"tem_erro": True, "trecho_corrigido": "I like to travel", "categoria": "pronuncia"}]
    )
    saida = await detectar_erro(estado, config(llm=llm))
    assert saida == {"tem_erro": False, "correcoes": []}


async def test_correcao_vazia_nao_e_enviada() -> None:
    estado = estado_inicial(
        usuario_id="u",
        sessao_id="s",
        idioma_alvo="en",
        idioma_materno="pt-BR",
        mensagem_texto="I has eat lunch",
    )
    saida = await detectar_erro(
        estado, config(llm=LLMStub([{"tem_erro": True, "trecho_corrigido": "   "}]))
    )
    assert saida == {"tem_erro": False, "correcoes": []}


async def test_confirmacao_chega_ao_tradutor_no_grafo_real() -> None:
    grafo = construir_grafo()
    primeiro = await grafo.ainvoke(
        estado_inicial(
            usuario_id="u",
            sessao_id="s",
            idioma_alvo="en",
            idioma_materno="pt-BR",
            mensagem_texto="não entendi",
            ultimo_audio_agente="Let's go.",
        )
    )
    oferta = primeiro["respostas"][0].texto
    llm = LLMStub(["Vamos lá."])
    segundo = await grafo.ainvoke(
        estado_inicial(
            usuario_id="u",
            sessao_id="s",
            idioma_alvo="en",
            idioma_materno="pt-BR",
            mensagem_texto="sim",
            ultimo_audio_agente="Let's go.",
            historico=[Turno("agente", oferta)],
        ),
        config(llm=llm),
    )
    assert segundo["intencao"] == "nao_entendi"
    assert segundo["respostas"][0].texto == 'Tradução:\n"Vamos lá."'
    assert len(llm.chamadas) == 1


@pytest.mark.parametrize(
    "mensagem",
    [
        "simples assim",
        "não, obrigado",
        "quero praticar outra frase",
        "não precisa traduzir",
        "não quero tradução",
    ],
)
async def test_oferta_nao_captura_conversa_ou_recusa(mensagem: str) -> None:
    from app.agents.nodes.intent import classificar_intencao

    estado = estado_inicial(
        usuario_id="u",
        sessao_id="s",
        idioma_alvo="en",
        idioma_materno="pt-BR",
        mensagem_texto=mensagem,
        ultimo_audio_agente="Let's go.",
        historico=[
            Turno(
                "agente",
                'Aqui está o que eu disse:\n\n"Let\'s go."\n\nQuer que eu mande a tradução?',
            )
        ],
    )
    saida = await classificar_intencao(estado)
    assert saida["intencao"] == "conversar"


async def test_tutor_recebe_correcao_atual_como_contexto() -> None:
    estado = estado_inicial(
        usuario_id="u",
        sessao_id="s",
        idioma_alvo="en",
        idioma_materno="pt-BR",
        mensagem_texto="I has eat lunch",
    )
    estado["correcao_texto"] = "I have eaten lunch"
    llm = LLMStub(["Vamos praticar outra frase."])
    await gerar_resposta(estado, config(llm=llm))
    mensagens = llm.chamadas[0]["mensagens"]
    assert mensagens[-1].papel == "user"
    assert json.loads(mensagens[-1].conteudo) == {
        "mensagem_aluno": estado["mensagem_texto"],
        "correcao_preparada": estado["correcao_texto"],
    }


async def test_correcao_nao_cria_prefill_no_provedor() -> None:
    estado = estado_inicial(
        usuario_id="u",
        sessao_id="s",
        idioma_alvo="en",
        idioma_materno="pt-BR",
        mensagem_texto="I has eat lunch",
    )
    estado["correcao_texto"] = "I have eaten lunch"
    pedidos: list[httpx.Request] = []

    def responder(pedido: httpx.Request) -> httpx.Response:
        pedidos.append(pedido)
        return httpx.Response(
            200,
            json={
                "content": [{"type": "text", "text": "Vamos praticar."}],
                "usage": {"input_tokens": 10, "output_tokens": 3},
            },
        )

    provedor = AnthropicProvider(
        modelos={"forte": "sonnet-test"}, transport=httpx.MockTransport(responder)
    )
    await provedor.complete(_montar_mensagens(estado), api_key="teste", perfil="forte")
    corpo = json.loads(pedidos[0].content)
    assert corpo["messages"][-1]["role"] == "user"
    assert (
        json.loads(corpo["messages"][-1]["content"])["correcao_preparada"]
        == estado["correcao_texto"]
    )


async def test_cabecalho_da_correcao_respeita_idioma_materno() -> None:
    estado = estado_inicial(usuario_id="u", sessao_id="s", idioma_alvo="es", idioma_materno="en-US")
    estado["tem_erro"] = True
    estado["correcoes"] = [Correcao("yo es", "yo soy", "Use the first person.", "gramatica")]
    saida = await gerar_correcao(estado)
    assert (
        saida["correcao_texto"]
        == '✏️ Correction\nYou said: "yo es"\nMore natural: "yo soy"\nUse the first person.'
    )


async def test_nao_entendi_apos_oferta_continua_pedido_de_ajuda() -> None:
    from app.agents.nodes.intent import classificar_intencao

    estado = estado_inicial(
        usuario_id="u",
        sessao_id="s",
        idioma_alvo="en",
        idioma_materno="pt-BR",
        mensagem_texto="não entendi",
        ultimo_audio_agente="Let's go.",
        historico=[
            Turno(
                "agente",
                'Aqui está o que eu disse:\n\n"Let\'s go."\n\nQuer que eu mande a tradução?',
            )
        ],
    )
    saida = await classificar_intencao(estado)
    assert saida["intencao"] == "nao_entendi"
