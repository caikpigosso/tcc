from collections.abc import Callable
from datetime import timedelta

import pytest

from app.agents import construir_grafo
from app.agents.nodes.intent import classificar_intencao
from app.agents.state import Agendamento, AgentState
from tests.conftest import AGORA_FIXO, LLMStub, config


@pytest.mark.parametrize(
    "texto",
    [
        "Me chama daqui uns 10 min",
        "Me chama daqui a 10 min",
        "Podemos continuar em 5 minutos?",
        "Let's continue in 10 minutes",
        "daqui uns10min",
        "daqui 2 dias",
        "Can we continue in 1 hour?",
        "Me chama de volta",
        "Me chame em dez minutos",
        "Text me in ten minutes",
    ],
)
async def test_pedido_relativo_consulta_classificador(
    estado: Callable[..., AgentState], texto: str
) -> None:
    llm = LLMStub([{"intencao": "agendar"}])

    saida = await classificar_intencao(estado(mensagem_texto=texto), config(llm=llm))

    assert saida["intencao"] == "agendar"
    assert len(llm.chamadas) == 1
    assert llm.chamadas[0]["perfil"] == "rapido"
    assert llm.chamadas[0]["json_mode"] is True


@pytest.mark.parametrize(
    "texto",
    [
        "O episódio termina em 10 min",
        "Não me chama daqui uns 10 min",
        "The movie ends in 10 minutes",
        "Meu irmão me chama de Caik",
    ],
)
async def test_sinal_relativo_nao_decide_agendar_sem_classificador(
    estado: Callable[..., AgentState], texto: str
) -> None:
    llm = LLMStub([{"intencao": "conversar"}])

    saida = await classificar_intencao(estado(mensagem_texto=texto), config(llm=llm))

    assert saida["intencao"] == "conversar"
    assert len(llm.chamadas) == 1


@pytest.mark.parametrize("texto", ["I like pizza", "I live in 10 Main Street", "Tenho 10 livros"])
async def test_conversa_comum_continua_sem_classificador(
    estado: Callable[..., AgentState], texto: str
) -> None:
    llm = LLMStub()

    saida = await classificar_intencao(estado(mensagem_texto=texto), config(llm=llm))

    assert saida["intencao"] == "conversar"
    assert llm.chamadas == []


async def test_grafo_agenda_retorno_relativo_sem_tutor_ou_corretor(
    estado: Callable[..., AgentState],
) -> None:
    retorno = AGORA_FIXO + timedelta(minutes=10)
    llm = LLMStub(
        [
            {"intencao": "agendar"},
            {
                "data_hora": retorno.isoformat(),
                "recorrencia": None,
                "topico": None,
                "ambiguo": False,
            },
        ]
    )

    saida = await construir_grafo().ainvoke(
        estado(mensagem_texto="Me chama daqui uns 10 min"),
        config(llm=llm, agora=lambda: AGORA_FIXO),
    )

    assert saida["agendamento"] == Agendamento(retorno, None, None, False)
    assert [chamada["perfil"] for chamada in llm.chamadas] == ["rapido", "rapido"]
    assert [resposta.tipo for resposta in saida["respostas"]] == ["texto"]
