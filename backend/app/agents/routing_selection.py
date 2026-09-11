"""Seleção explícita do agente de destino a partir do pedido do aluno (ADR-010).

A troca de professor é determinística: nasce de um pedido atual do aluno, nunca
de citação, hipótese, negação ou da simples presença de um idioma no texto. O
módulo é puro — recebe os destinos já filtrados pelo dono e devolve ids.

`selecionar` devolve ``None`` quando não há pedido de troca e a tupla dos
destinos possíveis quando há. Mais de um id significa pedido ambíguo: cabe ao
roteador pedir esclarecimento, não escolher por conta própria.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from typing import NamedTuple


class Destino(NamedTuple):
    """Agente ativo do aluno, candidato a receber a conversa."""

    id: str
    nome: str
    identificador: str
    idioma: str


_COMANDO = re.compile(r"^/agente\s+(?P<alvo>.+)$")
_CITACAO = re.compile(r"[\"“”'](?P<dentro>[^\"“”']*)[\"“”']")
_NEGACAO = re.compile(r"\b(nao|nunca|jamais|nenhum|nenhuma)\b")
_HIPOTESE = re.compile(r"\b(se|caso|talvez|quando|seria|fosse)\b")
_PEDIDO = re.compile(
    r"\b(quero|queria|gostaria|prefiro|pode|poderia|chama|chamar|falar|fala"
    r"|estudar|estudo|praticar|pratica|aula|vamos|troca|trocar|muda|mudar|volta|voltar)\b"
)

_IDIOMAS = {
    "ingles": "en",
    "portugues": "pt",
    "espanhol": "es",
    "frances": "fr",
    "alemao": "de",
    "italiano": "it",
}


def _normalizar(texto: str) -> str:
    """Minúsculas sem acento — o aluno digita ``ingles`` tanto quanto ``inglês``."""
    decomposto = unicodedata.normalize("NFKD", texto.lower())
    return "".join(c for c in decomposto if not unicodedata.combining(c)).strip()


def _e_a_propria_identidade(texto: str, destino: Destino) -> bool:
    """A mensagem inteira é o nome ou o identificador do agente."""
    return texto in {_normalizar(destino.nome), _normalizar(destino.identificador)}


def _cita_identidade(texto: str, destino: Destino) -> bool:
    """O nome ou o identificador aparece como palavra inteira na mensagem."""
    return any(
        re.search(rf"\b{re.escape(_normalizar(termo))}\b", texto)
        for termo in (destino.nome, destino.identificador)
    )


def _idioma_pedido(texto: str) -> str | None:
    """Código do idioma citado no pedido, quando há exatamente um."""
    achados = {codigo for nome, codigo in _IDIOMAS.items() if re.search(rf"\b{nome}\b", texto)}
    return achados.pop() if len(achados) == 1 else None


def selecionar(texto: str, destinos: Sequence[Destino]) -> tuple[str, ...] | None:
    """Destinos que o pedido atual autoriza; ``None`` quando não há pedido.

    A ordem de decisão importa: o comando explícito vence, a citação é removida
    antes de qualquer leitura, e negação ou hipótese encerram a análise. Só então
    o nome do agente e, por último, o idioma são considerados.
    """
    if not destinos:
        return None

    bruto = _normalizar(texto)
    comando = _COMANDO.match(bruto)
    if comando is not None:
        alvo = _normalizar(comando.group("alvo"))
        return tuple(d.id for d in destinos if _e_a_propria_identidade(alvo, d)) or None

    # O que está entre aspas é fala relatada, não pedido do aluno.
    limpo = _normalizar(_CITACAO.sub(" ", texto))
    if _NEGACAO.search(limpo) or _HIPOTESE.search(limpo):
        return None

    sozinho = tuple(d.id for d in destinos if _e_a_propria_identidade(limpo, d))
    if sozinho:
        return sozinho

    if not _PEDIDO.search(limpo):
        return None

    citados = tuple(d.id for d in destinos if _cita_identidade(limpo, d))
    if citados:
        return citados

    idioma = _idioma_pedido(limpo)
    if idioma is None:
        return None
    return tuple(d.id for d in destinos if _normalizar(d.idioma).split("-")[0] == idioma) or None
