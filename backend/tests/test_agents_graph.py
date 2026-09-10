"""Roteamento ponta a ponta do grafo (docs/DAG.md §2–§4)."""

from __future__ import annotations

from app.agents import construir_grafo
from tests.conftest import LLMStub, RAGStub, config


async def test_conversa_sem_erro(estado) -> None:
    llm = LLMStub([{"tem_erro": False}, "Nice! Where did you go?"])
    rag = RAGStub(["trecho sobre viagens"])
    saida = await construir_grafo().ainvoke(
        estado(mensagem_texto="I traveled to Rome last week"), config(llm=llm, rag=rag)
    )
    tipos = [r.tipo for r in saida["respostas"]]
    assert tipos == ["texto"]
    assert saida["contexto_rag"] == ["trecho sobre viagens"]
    assert [c["perfil"] for c in llm.chamadas] == ["forte", "forte"]


async def test_conversa_com_erro_gera_correcao_primeiro(estado) -> None:
    llm = LLMStub(
        [
            {
                "tem_erro": True,
                "trecho_original": "I has eat",
                "trecho_corrigido": "I have eaten",
                "explicacao": "x",
                "categoria": "gramatica",
            },
            "Sounds good! What did you eat?",
        ]
    )
    saida = await construir_grafo().ainvoke(
        estado(mensagem_texto="I has eat lunch today", mensagem_era_audio=True),
        config(llm=llm, rag=RAGStub()),
    )
    tipos = [r.tipo for r in saida["respostas"]]
    assert tipos == ["correcao", "audio"]


async def test_ramo_agendar(estado, agora) -> None:
    llm = LLMStub(
        [
            {"intencao": "agendar"},
            {"data_hora": "2026-09-11T19:00:00-04:00", "ambiguo": False},
        ]
    )
    saida = await construir_grafo().ainvoke(
        estado(mensagem_texto="podemos continuar amanhã às 19h?"), config(llm=llm, agora=agora)
    )
    assert saida["intencao"] == "agendar"
    assert saida["agendamento"].ambiguo is False
    assert saida["respostas"][0].tipo == "texto"
    assert "Combinado" in saida["respostas"][0].texto


async def test_ramo_url(estado) -> None:
    rag = RAGStub()
    saida = await construir_grafo().ainvoke(
        estado(mensagem_texto="https://exemplo.com/artigo"), config(rag=rag)
    )
    assert saida["intencao"] == "enviar_url"
    assert rag.urls == [("u-1", "https://exemplo.com/artigo")]
    assert "Recebi o link" in saida["respostas"][0].texto


async def test_ramo_nao_entendi(estado) -> None:
    saida = await construir_grafo().ainvoke(
        estado(mensagem_texto="não entendi", ultimo_audio_agente="Let's go."), config()
    )
    assert saida["intencao"] == "nao_entendi"
    assert "Let's go." in saida["respostas"][0].texto


async def test_ramo_encerrar(estado) -> None:
    saida = await construir_grafo().ainvoke(estado(mensagem_texto="tchau"), config())
    assert saida["intencao"] == "encerrar"
    assert "See you" in saida["respostas"][0].texto


async def test_modo_proativo_pula_deteccao(estado) -> None:
    llm = LLMStub(["Hi! Ready to practice? Let's talk about the BBC article."])
    rag = RAGStub(["BBC: global economy"])
    saida = await construir_grafo().ainvoke(
        estado(modo="proativo", preferencia_audio=False), config(llm=llm, rag=rag)
    )
    assert [c["perfil"] for c in llm.chamadas] == ["forte"]  # só gerar_resposta
    assert saida["respostas"][0].tipo == "texto"
    assert "BBC" in saida["respostas"][0].texto
