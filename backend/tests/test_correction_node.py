"""Nós detectar_erro / gerar_correcao (SPEC-RF02)."""

from __future__ import annotations

from app.agents.nodes.correction import (
    detectar_erro,
    deve_analisar,
    formatar_correcao,
    gerar_correcao,
)
from app.agents.state import Correcao
from tests.conftest import LLMStub, config


def test_deve_analisar_guardas() -> None:
    assert not deve_analisar("ok")
    assert not deve_analisar("👍")
    assert not deve_analisar("   ")
    assert not deve_analisar("I has")
    assert deve_analisar("I has eat lunch")


async def test_mensagem_curta_nao_chama_llm(estado) -> None:
    llm = LLMStub()
    out = await detectar_erro(estado(mensagem_texto="ok"), config(llm=llm))
    assert out == {"tem_erro": False, "correcao": None}
    assert llm.chamadas == []


async def test_erro_detectado(estado) -> None:
    llm = LLMStub(
        [
            {
                "tem_erro": True,
                "trecho_original": "I has eat lunch",
                "trecho_corrigido": "I have eaten lunch",
                "explicacao": "Present perfect usa 'have' + particípio.",
                "categoria": "gramatica",
            }
        ]
    )
    out = await detectar_erro(estado(mensagem_texto="I has eat lunch"), config(llm=llm))
    assert out["tem_erro"] is True
    assert out["correcao"].trecho_corrigido == "I have eaten lunch"
    assert llm.chamadas[0]["perfil"] == "forte"
    assert llm.chamadas[0]["json_mode"] is True


async def test_sem_erro(estado) -> None:
    llm = LLMStub([{"tem_erro": False}])
    out = await detectar_erro(estado(mensagem_texto="I like to travel"), config(llm=llm))
    assert out["tem_erro"] is False


async def test_categoria_invalida_vira_gramatica(estado) -> None:
    llm = LLMStub(
        [
            {
                "tem_erro": True,
                "trecho_original": "a b c d",
                "trecho_corrigido": "x",
                "categoria": "??",
            }
        ]
    )
    out = await detectar_erro(estado(mensagem_texto="a b c d"), config(llm=llm))
    assert out["correcao"].categoria == "gramatica"


async def test_modo_proativo_nao_analisa(estado) -> None:
    llm = LLMStub()
    out = await detectar_erro(estado(modo="proativo", mensagem_texto="a b c d"), config(llm=llm))
    assert out["tem_erro"] is False and llm.chamadas == []


def test_formatar_correcao() -> None:
    txt = formatar_correcao(Correcao("I has", "I have", "Concordância.", "gramatica"))
    assert txt.startswith("✏️ Correção")
    assert '"I has"' in txt and '"I have"' in txt and "Concordância." in txt


async def test_gerar_correcao_sem_erro(estado) -> None:
    out = await gerar_correcao(estado())
    assert out == {"correcao_texto": None}
