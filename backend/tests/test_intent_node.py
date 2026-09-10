"""Nó classificar_intencao (SPEC-RF01/03/04/05)."""

from __future__ import annotations

from app.agents.nodes.intent import classificar_intencao
from tests.conftest import LLMStub, config


async def test_url_sozinha_e_enviar_url(estado) -> None:
    out = await classificar_intencao(estado(mensagem_texto="https://bbc.com/news/x"))
    assert out["intencao"] == "enviar_url"
    assert out["url_enviada"] == "https://bbc.com/news/x"


async def test_url_com_texto_relevante_e_conversar(estado) -> None:
    out = await classificar_intencao(
        estado(mensagem_texto="What do you think about this article? https://bbc.com/news/x")
    )
    assert out["intencao"] == "conversar"
    assert out["url_enviada"] == "https://bbc.com/news/x"


async def test_nao_entendi_exige_audio_anterior(estado) -> None:
    sem = await classificar_intencao(estado(mensagem_texto="não entendi"))
    com = await classificar_intencao(
        estado(mensagem_texto="não entendi", ultimo_audio_agente="Let's talk.")
    )
    assert sem["intencao"] == "conversar"
    assert com["intencao"] == "nao_entendi"


async def test_encerrar(estado) -> None:
    out = await classificar_intencao(estado(mensagem_texto="Tchau, até amanhã!"))
    assert out["intencao"] == "encerrar"


async def test_conversa_comum_nao_chama_llm(estado) -> None:
    llm = LLMStub()
    out = await classificar_intencao(estado(mensagem_texto="I like pizza"), config(llm=llm))
    assert out["intencao"] == "conversar"
    assert llm.chamadas == []


async def test_sinal_de_agendamento_consulta_llm(estado) -> None:
    llm = LLMStub([{"intencao": "agendar"}])
    out = await classificar_intencao(
        estado(mensagem_texto="podemos continuar amanhã às 19h?"), config(llm=llm)
    )
    assert out["intencao"] == "agendar"
    assert llm.chamadas[0]["perfil"] == "rapido"


async def test_llm_resposta_invalida_cai_em_conversar(estado) -> None:
    llm = LLMStub(["isso não é json"])
    out = await classificar_intencao(estado(mensagem_texto="amanhã"), config(llm=llm))
    assert out["intencao"] == "conversar"


async def test_modo_proativo_sempre_conversar(estado) -> None:
    out = await classificar_intencao(estado(modo="proativo"))
    assert out["intencao"] == "conversar"


async def test_palavras_terminadas_em_h_ou_as_nao_sao_agendamento(estado) -> None:
    """Regressão: 'lunch', 'has', 'wash' não podem disparar a chamada ao LLM."""
    llm = LLMStub()
    for frase in ("I has eat lunch today", "I wash the dishes", "she has a cat"):
        out = await classificar_intencao(estado(mensagem_texto=frase), config(llm=llm))
        assert out["intencao"] == "conversar", frase
    assert llm.chamadas == []


async def test_horario_explicito_dispara_llm(estado) -> None:
    llm = LLMStub([{"intencao": "agendar"}, {"intencao": "agendar"}, {"intencao": "agendar"}])
    for frase in ("me chama às 19h", "let's talk at 7pm", "pode ser 19:30?"):
        out = await classificar_intencao(estado(mensagem_texto=frase), config(llm=llm))
        assert out["intencao"] == "agendar", frase
