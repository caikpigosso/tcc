"""Fronteira de geração segmentada e resolução das preferências do turno."""

import re

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.agents.conversation_language import preferencia_conversa
from app.agents.language import tentativa_no_alvo
from app.agents.state import AgentState, Resposta, TipoResposta
from app.voice.catalog import validar_perfil
from app.voice.preferences import AgenteVoz, ConfiguracaoVoz, ConfiguracaoVozInvalida, PapelIdioma

_MARCACAO = re.compile(
    r"[\[\]{}<>]|```|\((?:laugh\w*|chuckl\w*|sigh\w*|whisper\w*|happy|sad|angry|excited|pause|break|risada\w*)\)",
    re.IGNORECASE,
)
_FALHAS = {
    "pt": "Desculpe, não consegui preparar essa resposta. Pode repetir?",
    "en": "Sorry, I could not prepare that response. Could you try again?",
    "es": "No pude preparar esa respuesta. ¿Puedes repetir?",
    "fr": "Je n’ai pas pu préparer cette réponse. Peux-tu répéter ?",
    "de": "Ich konnte diese Antwort nicht vorbereiten. Kannst du es noch einmal versuchen?",
    "it": "Non sono riuscito a preparare questa risposta. Puoi riprovare?",
    "ja": "返答を準備できませんでした。もう一度お願いします。",
    "ko": "답변을 준비하지 못했습니다. 다시 말씀해 주세요.",
    "zh": "抱歉，我未能准备好回复。请再试一次。",
}


class Segmento(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    idioma: PapelIdioma
    texto: str = Field(min_length=1, max_length=2000)

    @field_validator("texto")
    @classmethod
    def texto_limpo(cls, texto: str) -> str:
        if not texto.strip() or _MARCACAO.search(texto):
            raise ValueError("Segmento contém marcação ou texto vazio.")
        return texto.strip()


class SaidaSegmentada(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    segmentos: list[Segmento] = Field(min_length=1, max_length=6)


def configuracao_ativa(state: AgentState) -> ConfiguracaoVoz | None:
    configuracao = state.get("configuracao_voz")
    return configuracao if configuracao is not None and configuracao.ativo else None


def snapshot_configuracao(bruto: str | None) -> tuple[ConfiguracaoVoz | None, bool]:
    if bruto is None:
        return None, False
    try:
        return ConfiguracaoVoz.model_validate_json(bruto), False
    except ValidationError:
        return None, True


def idioma_do_agente(state: AgentState, agente: AgenteVoz) -> str:
    papel = papeis_permitidos(state, agente)[0]
    return {
        "alvo": state.get("idioma_alvo", "en"),
        "materno": state.get("idioma_materno", "pt-BR"),
    }[papel]


def papeis_permitidos(state: AgentState, agente: AgenteVoz) -> tuple[PapelIdioma, ...]:
    configuracao = configuracao_ativa(state)
    if configuracao is None:
        return ("materno",)
    politica = {
        "tutor": configuracao.agentes.tutor,
        "apoio": configuracao.agentes.apoio,
        "correcao": configuracao.agentes.correcao,
    }[agente]
    if agente == "tutor" and politica == "bilingue":
        escolha = preferencia_conversa(state)
        if escolha is not None:
            return (escolha,)
    permitidos: dict[str, tuple[PapelIdioma, ...]] = {
        "materno": ("materno",),
        "alvo": ("alvo",),
        "bilingue": ("materno", "alvo"),
    }
    return permitidos[politica]


def instrucao_segmentos(state: AgentState, agente: AgenteVoz) -> str:
    papeis = papeis_permitidos(state, agente)
    permitidos = ", ".join(papeis)
    return (
        "\nProduza SOMENTE JSON no formato "
        '{"segmentos":[{"idioma":"' + papeis[0] + '","texto":"..."}]}. '
        f"Os papéis permitidos para este agente são: {permitidos}. "
        f"materno corresponde a {state.get('idioma_materno', 'pt-BR')} e alvo a "
        f"{state.get('idioma_alvo', 'en')}. Cada segmento deve estar inteiramente no idioma "
        "indicado, exceto citações literais necessárias. Use de 1 a 3 blocos coerentes, "
        "no máximo 2000 caracteres por bloco e 6000 no total. Cada bloco vira uma mensagem "
        "separada para o aluno: não parta um mesmo raciocínio em blocos diferentes e só abra "
        "um bloco novo quando o idioma mudar. A alternância é opcional. "
        + _direcionamento_idioma(state, papeis)
        + "A política de idiomas acima prevalece sobre as orientações gerais de idioma. "
        "Não inclua voz, provedor, direção expressiva, tags, colchetes ou markdown."
    )


def _direcionamento_idioma(state: AgentState, papeis: tuple[PapelIdioma, ...]) -> str:
    """Equilibra a mistura pelo que o aluno acabou de produzir (SPEC-RF01 §17).

    Só faz sentido quando os dois papéis estão liberados: com um papel único a
    política já decidiu. Sem isto, um aluno que pergunta inteiramente no idioma
    alvo recebe a resposta quase toda no materno — ele arrisca e não ouve de
    volta o idioma que veio praticar.
    """
    if len(papeis) < 2:
        return ""
    if not tentativa_no_alvo(
        state.get("mensagem_texto") or "",
        state.get("idioma_materno", "pt-BR"),
        state.get("idioma_alvo", "en"),
    ):
        return ""
    return (
        "O aluno arriscou uma fala no idioma alvo nesta mensagem: responda "
        "predominantemente em alvo, reservando materno para o que ele não "
        "entenderia de outro jeito. "
    )


def resposta_segura(state: AgentState, agente: AgenteVoz) -> Resposta:
    idioma = idioma_do_agente(state, agente)
    texto = _FALHAS.get(idioma.split("-", 1)[0], _FALHAS["en"])
    return Resposta(
        "texto",
        texto,
        idioma=idioma if idioma.split("-", 1)[0] in _FALHAS else "en",
        agente_origem=agente,
        voz_configurada=True,
    )


def _juntar_vizinhos(segmentos: list[Segmento]) -> list[Segmento]:
    """Funde blocos seguidos no mesmo idioma (SPEC-RF01 §12).

    Cada bloco vira uma mensagem separada no WhatsApp. Dois blocos seguidos no
    mesmo idioma usam o mesmo perfil de voz, então separá-los não preserva nada:
    só pica a fala em notas de voz que o aluno precisa tocar uma a uma. Trocas de
    idioma continuam separadas — ali a voz muda de verdade.
    """
    juntados: list[Segmento] = []
    for segmento in segmentos:
        anterior = juntados[-1] if juntados else None
        if anterior is None or anterior.idioma != segmento.idioma:
            juntados.append(segmento)
            continue
        unido = f"{anterior.texto} {segmento.texto}"
        if len(unido) > 2000:  # um áudio longo demais é pior que dois
            juntados.append(segmento)
            continue
        juntados[-1] = anterior.model_copy(update={"texto": unido})
    return juntados


def resolver_segmentos(
    bruto: str, state: AgentState, agente: AgenteVoz, *, tipo: TipoResposta
) -> list[Resposta]:
    """Valida estrutura e política; rótulos não comprovam o idioma semântico do texto."""
    try:
        saida = SaidaSegmentada.model_validate_json(bruto)
    except ValidationError:
        return [resposta_segura(state, agente)]
    permitidos = papeis_permitidos(state, agente)
    if sum(len(s.texto) for s in saida.segmentos) > 6000 or any(
        s.idioma not in permitidos for s in saida.segmentos
    ):
        return [resposta_segura(state, agente)]
    configuracao = configuracao_ativa(state)
    respostas: list[Resposta] = []
    for segmento in _juntar_vizinhos(list(saida.segmentos)):
        idioma = {
            "alvo": state.get("idioma_alvo", "en"),
            "materno": state.get("idioma_materno", "pt-BR"),
        }[segmento.idioma]
        perfil = (
            {"materno": configuracao.materno, "alvo": configuracao.alvo}[segmento.idioma]
            if configuracao
            else None
        )
        if perfil is not None and perfil.idioma != idioma:
            perfil = None
        if perfil is not None:
            try:
                validar_perfil(perfil)
            except ConfiguracaoVozInvalida:
                perfil = None
        respostas.append(
            Resposta(
                tipo,
                segmento.texto,
                idioma=idioma,
                agente_origem=agente,
                perfil_voz=perfil,
                voz_configurada=True,
            )
        )
    return respostas
