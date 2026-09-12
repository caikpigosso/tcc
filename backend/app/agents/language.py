"""Detecção local de idioma: filtra feedback do avaliador e orienta a resposta do tutor."""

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


#: Palavras mínimas para um trecho contar como tentativa de conversa no alvo.
#:
#: Um estrangeirismo solto ("muito nice") não é o aluno arriscando o idioma;
#: tratá-lo como tentativa faria o tutor responder em inglês sem motivo.
_MIN_PALAVRAS_TENTATIVA = 3


def tentativa_no_alvo(texto: str, idioma_materno: str, idioma_alvo: str) -> bool:
    """O aluno arriscou uma fala no idioma alvo nesta mensagem?

    Mensagens de aula são mistas por natureza ("Beleza, então vamos lá. What's
    your favorite character?"), e a confiança sobre o texto inteiro afoga a
    tentativa no meio do materno. Por isso a detecção é por trecho: basta um
    pedaço com corpo no idioma alvo para o aluno estar praticando, e o tutor
    deve responder à altura em vez de devolver tudo no materno.
    """
    materno = _IDIOMAS.get(idioma_materno.split("-", 1)[0].lower())
    alvo = _IDIOMAS.get(idioma_alvo.split("-", 1)[0].lower())
    if materno is None or alvo is None or materno == alvo or not texto.strip():
        return False
    for trecho in _detector(materno, alvo).detect_multiple_languages_of(texto):
        if trecho.language != alvo:
            continue
        if len(texto[trecho.start_index : trecho.end_index].split()) >= _MIN_PALAVRAS_TENTATIVA:
            return True
    return False
