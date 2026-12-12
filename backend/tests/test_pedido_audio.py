"""Pedido de áudio por texto (SPEC-RF01, regra 4; T01.35–T01.37).

O aluno escreve que quer ouvir a resposta e ela sai em áudio só neste turno,
sem tocar na preferência salva. Grafo real com LLM dublê: nenhum teste toca a rede.
"""

from __future__ import annotations

import pytest

from app.agents import construir_grafo
from app.agents.audio_request import pediu_audio
from app.agents.nodes.responder import gerar_resposta
from tests.conftest import LLMStub, RAGStub, config

PEDIDOS = [
    "como ficaria isso em audio",
    "como ficaria isso em áudio?",
    "manda em áudio",
    "me manda um áudio",
    "responde por áudio por favor",
    "áudio?",
    "Áudio, por favor",
    "pode ser em áudio?",
    "fala isso em voz alta",
    "lê em voz alta pra mim",
    "quero ouvir como fala",
    "como se pronuncia software?",
    "pronuncia isso pra mim",
    "se puder, manda em áudio",
    "se você puder manda em áudio",
    "não sei como fica isso em áudio",
    "você consegue mandar áudio?",
    "send it as audio",
    "reply with a voice note",
    "say it out loud",
    "let me hear it",
    "how do you pronounce schedule?",
    "in audio please",
]

NAO_PEDIDOS = [
    "não precisa mandar em áudio",
    "para de mandar áudio",
    "don't send audio",
    "o áudio que você mandou estava baixo",
    "não entendi o áudio",
    "não entendi o que você falou em áudio",
    "isso foi em áudio?",
    "se eu mandar áudio você entende?",
    "quando você manda áudio fica melhor",
    'ele disse "manda em áudio"',
    "manda em texto",
    "vamos falar de áudio e vídeo",
    "quero ouvir música em inglês",
    "I like to listen to audio books",
    "como se diz cachorro em inglês?",
    "fala sobre seu dia",
    "I like talk about software development",
]


@pytest.mark.parametrize("texto", PEDIDOS)
def test_reconhece_pedido_de_audio(texto: str) -> None:
    assert pediu_audio(texto)


@pytest.mark.parametrize("texto", NAO_PEDIDOS)
def test_mencao_negacao_e_condicao_nao_sao_pedido(texto: str) -> None:
    assert not pediu_audio(texto)


def _prompt_do_tutor(llm: LLMStub) -> str:
    sistemas = [
        c["mensagens"][0].conteudo
        for c in llm.chamadas
        if c["mensagens"][0].conteudo.startswith("Você é um tutor")
    ]
    assert len(sistemas) == 1
    return sistemas[0]


async def test_pedido_escrito_faz_a_resposta_sair_em_audio(estado) -> None:
    """T01.35: o caso real — o tutor dizia que não conseguia mandar áudio."""
    llm = LLMStub([{"tem_erro": False}, "I like to talk about software development."])

    saida = await construir_grafo().ainvoke(
        estado(mensagem_texto="como ficaria isso em áudio?", preferencia_audio=False),
        config(llm=llm, rag=RAGStub()),
    )

    assert [r.tipo for r in saida["respostas"]] == ["audio"]
    prompt = _prompt_do_tutor(llm)
    assert "O aluno pediu para ouvir" in prompt
    assert "nunca diga que não consegue enviar ou reproduzir áudio" in prompt


async def test_sem_pedido_continua_em_texto(estado) -> None:
    """T01.36: mensagem comum, sem preferência de áudio, segue em texto."""
    llm = LLMStub([{"tem_erro": False}, "Nice! What do you build?"])

    saida = await construir_grafo().ainvoke(
        estado(mensagem_texto="I build web apps", preferencia_audio=False),
        config(llm=llm, rag=RAGStub()),
    )

    assert [r.tipo for r in saida["respostas"]] == ["texto"]
    prompt = _prompt_do_tutor(llm)
    assert "O aluno pediu para ouvir" not in prompt
    # A regra geral vale sempre: o tutor não nega a capacidade de áudio.
    assert "nunca diga que não consegue enviar ou reproduzir áudio" in prompt


async def test_sessao_proativa_ignora_texto_e_segue_a_preferencia(estado) -> None:
    """T01.37: no modo proativo não há fala do aluno; vale só a preferência."""
    llm = LLMStub(["Hi! Ready to practice?"])

    saida = await gerar_resposta(
        estado(modo="proativo", mensagem_texto="manda em áudio", preferencia_audio=False),
        config(llm=llm),
    )

    assert saida["resposta_em_audio"] is False
    assert "O aluno pediu para ouvir" not in _prompt_do_tutor(llm)
