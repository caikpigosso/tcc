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
