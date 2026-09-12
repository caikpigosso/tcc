import pytest

from app.agents import routing_selection


@pytest.mark.parametrize(
    "texto", ["Ana", "/agente ana", "quero estudar inglês", "quero falar com Ana"]
)
def test_pedido_atual_seleciona_destino(texto: str) -> None:
    destinos = [routing_selection.Destino("a", "Ana", "ana", "en")]
    assert routing_selection.selecionar(texto, destinos) == ("a",)


@pytest.mark.parametrize(
    "texto",
    [
        "não quero falar com Ana",
        "se eu quiser falar com Ana",
        'ela disse "quero estudar inglês"',
        "I study English",
        "sim",
    ],
)
def test_mencao_nao_transfere(texto: str) -> None:
    destinos = [routing_selection.Destino("a", "Ana", "ana", "en")]
    assert routing_selection.selecionar(texto, destinos) is None


def test_idioma_compartilhado_exige_esclarecimento() -> None:
    destinos = [
        routing_selection.Destino("a", "Ana", "ana", "en"),
        routing_selection.Destino("b", "Ben", "ben", "en"),
    ]
    assert routing_selection.selecionar("quero estudar inglês", destinos) == ("a", "b")


# ------------------------------- pedidos no idioma alvo (ADR-010, seleção)

ESPANHOL = routing_selection.Destino("es", "espanhol", "espanhol", "es")
INGLES = routing_selection.Destino("en", "Professor", "professor", "en")


@pytest.mark.parametrize(
    "texto",
    [
        # A frase real que motivou o caso: o aluno de inglês pediu em inglês.
        "Okay, I like talk to instructor for Spanish, please.",
        "I want to talk to the Spanish teacher",
        "can you switch me to Spanish?",
        "switch to Spanish",
        "I'd like to practice Spanish",
        "please put me with the Spanish teacher",
    ],
)
def test_pedido_no_idioma_alvo_seleciona_destino(texto: str) -> None:
    assert routing_selection.selecionar(texto, [ESPANHOL, INGLES]) == ("es",)


@pytest.mark.parametrize(
    "texto",
    [
        # Falar sobre o idioma dentro da aula não é pedir para trocar de professor.
        "I study English",
        "I like English",
        "I am learning Spanish",
        "My English is basic",
        "I think English is hard",
        # Negação e hipótese também precisam valer no idioma alvo.
        "I don't want to talk to the Spanish teacher",
        "if I want to talk to the Spanish teacher",
        "yes",
    ],
)
def test_frase_de_aula_no_idioma_alvo_nao_transfere(texto: str) -> None:
    assert routing_selection.selecionar(texto, [ESPANHOL, INGLES]) is None


def test_nome_do_agente_em_pedido_no_idioma_alvo() -> None:
    ana = routing_selection.Destino("a", "Ana", "ana", "es")
    assert routing_selection.selecionar("let me talk to Ana", [ana, INGLES]) == ("a",)


def test_citacao_no_idioma_alvo_continua_sendo_fala_relatada() -> None:
    assert (
        routing_selection.selecionar(
            'she said "I want to talk to the Spanish teacher"', [ESPANHOL, INGLES]
        )
        is None
    )
