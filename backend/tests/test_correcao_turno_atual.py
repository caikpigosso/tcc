import json

import pytest

from app.agents import construir_grafo, estado_inicial
from app.agents.nodes.correction import detectar_erro
from app.agents.state import Turno
from tests.conftest import LLMStub, config


@pytest.mark.parametrize(
    ("mensagem", "original", "corrigido", "materno", "alvo"),
    [
        ("Do que falamos hoje ?", "Do que falamos hoje ?", "Do que falamos hoje?", "pt-BR", "en"),
        (
            "Do que falamos hoje ?",
            "Do que falamos hoje ?",
            "What did we talk about today?",
            "pt-BR",
            "en",
        ),
        ("Eu gosto de anime", "Eu gosto de anime", "I like anime", "pt-BR", "en"),
        ("Me ajuda: I has a car", "Me ajuda", "Help me", "pt-BR", "en"),
        (
            "What did we discuss today?",
            "What did we discuss today?",
            "De que falamos hoje?",
            "en",
            "pt-BR",
        ),
        ("How are you ?", "How are you ?", "How are you?", "pt-BR", "en"),
    ],
)
async def test_rejeita_correcao_materna_ou_apenas_espacamento(
    mensagem: str, original: str, corrigido: str, materno: str, alvo: str
) -> None:
    estado = estado_inicial(
        usuario_id="u",
        sessao_id="s",
        idioma_alvo=alvo,
        idioma_materno=materno,
        mensagem_texto=mensagem,
    )
    llm = LLMStub(
        [
            {
                "tem_erro": True,
                "trecho_original": original,
                "trecho_corrigido": corrigido,
                "categoria": "gramatica",
            }
        ]
    )

    saida = await detectar_erro(estado, config(llm=llm))

    assert saida == {"tem_erro": False, "correcao": None}


async def test_mensagem_mista_ainda_corrige_tentativa_no_alvo() -> None:
    estado = estado_inicial(
        usuario_id="u",
        sessao_id="s",
        idioma_alvo="en",
        idioma_materno="pt-BR",
        mensagem_texto="Me ajuda: I has a car",
    )
    llm = LLMStub(
        [
            {
                "tem_erro": True,
                "trecho_original": "I has a car",
                "trecho_corrigido": "I have a car",
                "categoria": "gramatica",
            }
        ]
    )

    saida = await detectar_erro(estado, config(llm=llm))

    assert saida["tem_erro"] is True
    assert saida["correcao"].trecho_corrigido == "I have a car"


async def test_explicacao_materna_nao_recebe_correcao_do_historico() -> None:
    estado = estado_inicial(
        usuario_id="u",
        sessao_id="s",
        idioma_alvo="en",
        idioma_materno="pt-BR",
        mensagem_texto="O que eu quis dizer é que as espadas são incríveis",
        historico=[
            Turno("aluno", "he’s swords is amazing"),
            Turno("agente", "Agora tente uma pergunta."),
        ],
    )
    llm = LLMStub(
        [
            {
                "tem_erro": True,
                "trecho_original": "he’s swords is amazing",
                "trecho_corrigido": "his swords are amazing",
                "categoria": "gramatica",
            },
            "Entendi o que você quis dizer.",
        ]
    )

    saida = await construir_grafo().ainvoke(estado, config(llm=llm))

    assert [r.tipo for r in saida["respostas"]] == ["texto"]
    assert saida["correcao"] is None
    entrada = json.loads(llm.chamadas[-1]["mensagens"][-1].conteudo)
    assert entrada == {
        "mensagem_aluno": estado["mensagem_texto"],
        "correcao_preparada": None,
    }


@pytest.mark.parametrize("original", [None, "", "   ", "he", "I was studying yesterday"])
async def test_detector_precisa_citar_trecho_da_mensagem_atual(original: str | None) -> None:
    estado = estado_inicial(
        usuario_id="u",
        sessao_id="s",
        idioma_alvo="en",
        idioma_materno="pt-BR",
        mensagem_texto="The swords are amazing",
    )
    llm = LLMStub(
        [
            {
                "tem_erro": True,
                "trecho_original": original,
                "trecho_corrigido": "his",
                "categoria": "gramatica",
            }
        ]
    )

    saida = await detectar_erro(estado, config(llm=llm))

    assert saida == {"tem_erro": False, "correcao": None}


@pytest.mark.parametrize(
    ("mensagem", "original"),
    [
        ("He is strong, and he’s swords is amazing", "he's swords is amazing"),
        ("He is strong, and he's swords is amazing", "he’s swords is amazing"),
        ("HE’S swords\n is amazing", "he's swords is amazing"),
        ("He is strong, and he’s swords is amazing", "he’s swords is amazing"),
    ],
)
async def test_correcao_atual_aceita_variacao_tipografica(mensagem: str, original: str) -> None:
    estado = estado_inicial(
        usuario_id="u",
        sessao_id="s",
        idioma_alvo="en",
        idioma_materno="pt-BR",
        mensagem_texto=mensagem,
        historico=[Turno("aluno", mensagem)],
    )
    llm = LLMStub(
        [
            {
                "tem_erro": True,
                "trecho_original": original,
                "trecho_corrigido": "his swords are amazing",
                "categoria": "gramatica",
            }
        ]
    )

    saida = await detectar_erro(estado, config(llm=llm))

    assert saida["tem_erro"] is True
    assert saida["correcao"] is not None
    assert saida["correcao"].trecho_corrigido == "his swords are amazing"
