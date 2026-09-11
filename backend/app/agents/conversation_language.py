"""Escolha explícita de idioma da conversa, limitada ao histórico disponível."""

import re
import unicodedata
from typing import Final

from app.agents.state import AgentState
from app.voice.preferences import PapelIdioma

_NOMES: Final = {
    "pt": ("portugues", "portuguese"),
    "en": ("ingles", "english"),
    "es": ("espanhol", "spanish", "espanol"),
    "fr": ("frances", "french", "francais"),
    "de": ("alemao", "german", "deutsch"),
    "it": ("italiano", "italian"),
    "ja": ("japones", "japanese"),
    "ko": ("coreano", "korean"),
    "zh": ("chines", "chinese", "mandarim", "mandarin"),
}
_FALAR: Final = re.compile(
    r"\b(?:fala|fale|falando|conversa|converse|conversar|conversando|responda|responde)"
    r"(?:\s+(?:comigo|com\s+a\s+gente))?\s+em\s+(?P<pt>\w+)\b"
    r"|\b(?:speak|talk|reply|respond)(?:\s+(?:to|with)\s+me)?"
    r"\s+(?:in\s+)?(?P<en>\w+)\b"
)
_IGNORAR: Final = re.compile(r"\b(?:como|how|se|if)\b")
_CANCELAR: Final = re.compile(r"\b(?:nao|not|never|don't|dont)\b")
_EXPLICAR: Final = re.compile(r"\b(?:explique|explica|explique-me|explain)\b")
_INTRODUCAO: Final = re.compile(
    r"\b(?:(?:por favor|please|agora|now|vamos|pode|poderia|voce|vai|continue|"
    r"continua|comeca|comece|ja|me|nao|don't|dont|do not|never|can you|could you|would you)\s+)+$"
)


def _normalizar(texto: str) -> str:
    texto = re.sub(r'"[^"\n]*"|“[^”\n]*”|«[^»\n]*»', "", texto)
    return "".join(
        letra
        for letra in unicodedata.normalize("NFD", texto.casefold())
        if not unicodedata.combining(letra)
    )


def preferencia_conversa(state: AgentState) -> PapelIdioma | None:
    """Pedido mais recente do aluno; ajuda pontual não altera turnos posteriores."""
    nomes: dict[str, PapelIdioma] = {}
    for papel, codigo in (
        ("materno", state.get("idioma_materno", "pt-BR")),
        ("alvo", state.get("idioma_alvo", "en")),
    ):
        for nome in _NOMES.get(codigo.split("-", 1)[0].lower(), ()):
            nomes[nome] = "materno" if papel == "materno" else "alvo"
    atual = _normalizar(state.get("mensagem_texto") or "")
    if _EXPLICAR.search(atual) and any(
        papel == "materno" and re.search(r"\b(?:em|in)\s+" + re.escape(nome) + r"\b", atual)
        for nome, papel in nomes.items()
    ):
        return None
    textos = [t.texto for t in state.get("historico", []) if t.papel == "aluno"]
    textos.append(state.get("mensagem_texto") or "")
    escolha: PapelIdioma | None = None
    for texto in textos:
        for oracao in re.split(r"[.!?;\n]|\bmas\b|\bbut\b", _normalizar(texto)):
            for pedido in _FALAR.finditer(oracao):
                antes = oracao[: pedido.start()]
                if _IGNORAR.search(antes):
                    continue
                prefixo = antes.rsplit(",", 1)[-1]
                if prefixo.strip() and not _INTRODUCAO.search(prefixo):
                    continue
                papel_escolhido = nomes.get(pedido.group("pt") or pedido.group("en"))
                if papel_escolhido is not None:
                    escolha = None if _CANCELAR.search(prefixo) else papel_escolhido
    return escolha
