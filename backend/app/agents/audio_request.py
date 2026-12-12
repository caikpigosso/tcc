"""Pedido de áudio por texto (SPEC-RF01, regra 4).

O aluno escreve "manda em áudio", "como fica isso em áudio?" ou "how do you
pronounce it?" e a resposta **deste turno** sai em voz. O pedido não altera a
preferência salva no perfil: alternar o formato de forma permanente continua
sendo feito no dashboard.

Heurística determinística, sem LLM: o turno não paga uma chamada a mais, e o
teste fixa exatamente o que conta como pedido. Menções ("o áudio que você
mandou"), negações ("não precisa mandar áudio") e condições ("se eu mandar
áudio...") não contam.
"""

from __future__ import annotations

import re
import unicodedata

# Formas imperativas/infinitivas: "mandou" e "enviei" relatam, não pedem.
_VERBO_PT = (
    r"(?:manda|mande|mandar|envia|envie|enviar|responde|responda|responder"
    r"|grava|grave|gravar|repete|repita|repetir|fala|fale|falar|diz|diga|dizer"
    r"|le|leia|ler|pronuncia|pronuncie|pronunciar)"
)
_VERBO_EN = r"(?:send|reply|respond|answer|say|read|repeat|record|speak|tell)"
_MIDIA_PT = r"(?:um\s+|uma\s+)?(?:audio|mensagem de voz|nota de voz)"
_MIDIA_EN = r"(?:an?\s+)?(?:audio|voice (?:message|note|memo))"
_CORTESIA = r"(?:[\s,]+(?:por favor|pf|pfv|pls|please))?"

_PEDIDOS = tuple(
    re.compile(p)
    for p in (
        # "manda isso em áudio", "responde por áudio", "fala em voz alta"
        rf"\b{_VERBO_PT}\b[^,]{{0,40}}?\b(?:em|por|num|no|como)\s+"
        rf"(?:{_MIDIA_PT}|voz alta|voz)\b",
        # "me manda um áudio", "grava uma mensagem de voz"
        rf"\b(?:manda|mande|mandar|envia|envie|enviar|grava|grave|gravar)\s+"
        rf"(?:(?:me|pra mim|para mim|isso|esse|essa|o|a)\s+)*{_MIDIA_PT}\b",
        # "lê em voz alta", "quero ouvir isso", "como se pronuncia ..."
        r"\bem voz alta\b",
        r"\b(?:quero|queria|gostaria de|deixa eu|me deixa|posso)\s+(?:ouvir|escutar)"
        r"(?=\s+(?:isso|como|a pronuncia|voce|vc|sua voz)\b|\s*$)",
        r"\bcomo (?:se )?pronuncia\b",
        r"\bpronuncia(?:r)?\s+(?:isso|essa|esse|pra mim|para mim)\b",
        # "send it as audio", "say it out loud", "let me hear it"
        rf"\b{_VERBO_EN}\b[^,]{{0,40}}?\b(?:in|as|by|via|with)\s+{_MIDIA_EN}\b",
        rf"\b(?:send|record)\s+(?:me\s+)?{_MIDIA_EN}\b",
        r"\b(?:say|read|speak)\b[^,]{0,30}?\b(?:out loud|aloud)\b",
        r"\b(?:let me|i want to|i'd like to|can i)\s+hear\b",
        r"\bhow (?:do you|do i|to) pronounce\b",
        r"\bpronounce (?:it|this|that) for me\b",
    )
)

# "isso em áudio?", "como ficaria isso em áudio", "áudio, por favor": o formato
# fecha a frase. Sozinho no meio dela ("o que você falou em áudio...") é menção.
_FORMATO_NO_FIM = re.compile(
    rf"(?:^|\b(?:em|por|como|num|in|as|via)\s+){_MIDIA_PT}{_CORTESIA}\s*$"
    rf"|\b(?:in|as|via)\s+{_MIDIA_EN}{_CORTESIA}\s*$"
)
_RELATO = re.compile(
    r"\b(?:mandou|mandei|enviou|enviei|falou|falei|disse|veio|chegou|foi"
    r"|sent|said|was)\b"
)

# Negação logo antes do pedido: "não precisa mandar", "para de mandar".
_NEGACAO = re.compile(
    r"\b(?:nao|sem|nunca|nem|para de|pare de|chega de|don't|dont|do not|stop|never)"
    r"(?:\s+\S+){0,2}\s*$"
)
# Condição que não é cortesia: "se eu mandar", mas não "se puder".
_CONDICAO = re.compile(
    r"\b(?:se|caso|quando|if|when|unless)\s+"
    r"(?!(?:voce\s+)?(?:puder|pode|possivel)\b|you\s+(?:can|could)\b|possible\b)"
)
_CITACAO = re.compile(r"""["“][^"”]*["”]|(?<!\w)'[^']*'(?!\w)""")
_ORACOES = re.compile(r"[.!?;\n]+|\b(?:mas|but)\b")


def _normalizar(texto: str) -> str:
    """Minúsculas, sem acento e sem trechos citados (citação não é comando)."""
    sem_acento = "".join(
        c
        for c in unicodedata.normalize("NFD", texto.casefold().replace("’", "'"))
        if unicodedata.category(c) != "Mn"
    )
    return _CITACAO.sub(" ", sem_acento)


def _vale(oracao: str, inicio: int) -> bool:
    """O trecho que antecede o pedido, na mesma vírgula, não o nega nem condiciona."""
    antes = oracao[:inicio].rsplit(",", 1)[-1]
    return not (_NEGACAO.search(antes) or _CONDICAO.search(antes))


def pediu_audio(texto: str) -> bool:
    """True se a mensagem escrita pede que a resposta deste turno saia em áudio."""
    for bruta in _ORACOES.split(_normalizar(texto)):
        oracao = " ".join(bruta.split())
        if not oracao:
            continue
        for padrao in _PEDIDOS:
            if any(_vale(oracao, m.start()) for m in padrao.finditer(oracao)):
                return True
        fim = _FORMATO_NO_FIM.search(oracao)
        if fim and not _RELATO.search(oracao) and _vale(oracao, fim.start()):
            return True
    return False
