import re
import unicodedata
from typing import Literal

_INICIO_PEDIDO = (
    r"(?:^|[,;:]\s*|\b(?:e|and)\s+|(?<=entendi)\s+|(?<=understand)\s+)"
    r"(?:(?:por favor|please|agora|now|entao|then|se puder|if you can)[,\s]+)*"
    r"(?:(?:voce\s+)?(?:pode|poderia|consegue)\s+(?:me\s+)?"
    r"|(?:can|could|would)\s+you\s+(?:please\s+)?)?"
)
_TRADUCAO = re.compile(
    _INICIO_PEDIDO + r"(?:traduz(?:a|ir)?|translate|(?:quero|manda|mande|me da)\s+(?:a\s+)?traducao"
    r"|traducao(?=\s*(?:por favor|[.!?]|$)))\b"
    r"(?!\s+(?:is|means|significa|e)\b)"
)
_TRANSCRICAO = re.compile(
    _INICIO_PEDIDO + r"(?:repete|repetir|escreve|escrever|manda em texto|repeat)\b"
)
_DIFICULDADE = re.compile(
    r"\b(?:nao (?:entendi|entendo|escutei)|(?:i )?(?:didn't|didnt|don't|do not) understand"
    r"|no entendi)\b|^\s*(?:what|¿?que)\s*$"
)
_CONDICAO = re.compile(
    r"\b(?:se|caso|quando|if|when|unless)\s+"
    r"(?!(?:voce\s+)?(?:puder|pode|possivel)\b|you\s+(?:can|could)\b|possible\b)"
)
_FUTURO = re.compile(r"\b(?:depois|mais tarde|amanha|later|tomorrow|eventually)\b")
_CITACAO = re.compile(r"""["“][^"”]*["”]|(?<!\w)'[^']*'(?!\w)""")
_RELATO = re.compile(r"\b(?:disse|falei|falou|afirmou|say|said|says)\s*(?::|que\b|that\b)[^.!?;]*")


def _pedido_sem_adiamento(padrao: re.Pattern[str], frase: str) -> bool:
    return any(
        not _FUTURO.search(re.split(r"\b(?:e|and)\b", frase[sinal.end() :], maxsplit=1)[0])
        for sinal in padrao.finditer(frase)
    )


def pedido_ajuda_atual(texto: str) -> Literal["traducao", "transcricao"] | None:
    """Reconhece ajuda atual sem transformar condição ou menção em comando RF03."""
    normalizado = "".join(
        caractere
        for caractere in unicodedata.normalize("NFD", texto.casefold().replace("’", "'"))
        if unicodedata.category(caractere) != "Mn"
    )
    sem_citacoes = _RELATO.sub(" ", _CITACAO.sub(" ", normalizado))
    dificuldade = False
    for trecho in re.split(r"[.!?;]+|\b(?:mas|but)\b", sem_citacoes):
        frase = trecho.strip()
        for sinal in _DIFICULDADE.finditer(frase):
            if not _CONDICAO.search(frase[: sinal.start()]):
                dificuldade = True
        if _CONDICAO.search(frase):
            continue
        if _pedido_sem_adiamento(_TRADUCAO, frase):
            return "traducao"
        if _pedido_sem_adiamento(_TRANSCRICAO, frase):
            dificuldade = True
    return "transcricao" if dificuldade else None
