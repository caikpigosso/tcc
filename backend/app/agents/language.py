"""Filtro local de trechos maternos antes de aceitar feedback do avaliador."""

from functools import lru_cache
from typing import Final

from lingua import Language, LanguageDetector, LanguageDetectorBuilder

_IDIOMAS: Final = {idioma.iso_code_639_1.name.lower(): idioma for idioma in Language.all()}


@lru_cache(maxsize=16)
def _detector(materno: Language, alvo: Language) -> LanguageDetector:
    return LanguageDetectorBuilder.from_languages(materno, alvo).build()


def trecho_materno(texto: str, idioma_materno: str, idioma_alvo: str) -> bool:
    """Rejeita trechos claramente maternos; ambiguidade não veta a prática no alvo."""
    materno = _IDIOMAS.get(idioma_materno.split("-", 1)[0].lower())
    alvo = _IDIOMAS.get(idioma_alvo.split("-", 1)[0].lower())
    if materno is None or alvo is None or materno == alvo:
        return False
    return _detector(materno, alvo).compute_language_confidence(texto, materno) >= 0.8
