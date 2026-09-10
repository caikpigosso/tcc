"""Nó transcrever_traduzir (SPEC-RF03)."""

from __future__ import annotations

from app.agents.nodes.fallback import transcrever_traduzir
from app.agents.state import Turno
from tests.conftest import LLMStub, config


async def test_passo1_transcricao_e_oferta(estado) -> None:
    llm = LLMStub()
    out = await transcrever_traduzir(
        estado(mensagem_texto="não entendi", ultimo_audio_agente="Let's talk about your trip."),
        config(llm=llm),
    )
    assert "Let's talk about your trip." in out["resposta_texto"]
    assert "tradução" in out["resposta_texto"].lower()
    assert llm.chamadas == []  # ainda não traduz


async def test_passo2_confirmacao_traduz(estado) -> None:
    llm = LLMStub(["Vamos falar da sua viagem."])
    hist = [Turno("agente", 'Aqui está o que eu disse: "..." Quer que eu mande a tradução?')]
    out = await transcrever_traduzir(
        estado(
            mensagem_texto="sim", ultimo_audio_agente="Let's talk about your trip.", historico=hist
        ),
        config(llm=llm),
    )
    assert "Vamos falar da sua viagem." in out["resposta_texto"]
    assert llm.chamadas[0]["perfil"] == "forte"


async def test_pedido_direto_traz_ambos(estado) -> None:
    llm = LLMStub(["Vamos falar da sua viagem."])
    out = await transcrever_traduzir(
        estado(mensagem_texto="traduz isso", ultimo_audio_agente="Let's talk about your trip."),
        config(llm=llm),
    )
    assert "Let's talk about your trip." in out["resposta_texto"]
    assert "Vamos falar da sua viagem." in out["resposta_texto"]


async def test_sem_audio_anterior(estado) -> None:
    out = await transcrever_traduzir(estado(mensagem_texto="não entendi"))
    assert "nenhum áudio" in out["resposta_texto"]
