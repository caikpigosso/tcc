"""Nó extrair_agendamento (SPEC-RF04 T04.1–T04.2)."""

from __future__ import annotations

from datetime import datetime, timezone

from app.agents.nodes.scheduling import extrair_agendamento
from tests.conftest import LLMStub, config


async def test_agendamento_claro(estado, agora) -> None:
    llm = LLMStub(
        [
            {
                "data_hora": "2026-09-11T19:00:00-04:00",
                "recorrencia": None,
                "topico": "viagens",
                "ambiguo": False,
            }
        ]
    )
    out = await extrair_agendamento(
        estado(mensagem_texto="amanhã às 19h, sobre viagens"), config(llm=llm, agora=agora)
    )
    ag = out["agendamento"]
    assert ag.ambiguo is False
    assert ag.data_hora == datetime(2026, 9, 11, 23, 0, tzinfo=timezone.utc)
    assert ag.topico == "viagens"
    assert "Combinado" in out["resposta_texto"]
    assert "viagens" in out["resposta_texto"]


async def test_agendamento_ambiguo(estado, agora) -> None:
    llm = LLMStub([{"data_hora": None, "ambiguo": True}])
    out = await extrair_agendamento(
        estado(mensagem_texto="mais tarde"), config(llm=llm, agora=agora)
    )
    assert out["agendamento"].ambiguo is True
    assert "dia e o horário" in out["resposta_texto"]


async def test_data_invalida_e_ambigua(estado, agora) -> None:
    llm = LLMStub([{"data_hora": "isso-nao-e-data", "ambiguo": False}])
    out = await extrair_agendamento(estado(mensagem_texto="x"), config(llm=llm, agora=agora))
    assert out["agendamento"].ambiguo is True


async def test_recorrencia(estado, agora) -> None:
    llm = LLMStub(
        [{"data_hora": "2026-09-11T08:00:00+00:00", "recorrencia": "diaria", "ambiguo": False}]
    )
    out = await extrair_agendamento(
        estado(mensagem_texto="todo dia 8h"), config(llm=llm, agora=agora)
    )
    assert out["agendamento"].recorrencia == "diaria"
    assert "todos os dias" in out["resposta_texto"]
