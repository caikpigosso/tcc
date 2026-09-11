from pydantic import ValidationError

from app.agents.segments import Segmento, idioma_do_agente, resposta_segura
from app.agents.services import LLMService
from app.agents.state import AgentState, Resposta
from app.llm.base import Mensagem

OFERTAS_TRADUCAO = {
    "pt": "Quer que eu mande a tradução?",
    "en": "Would you like me to send the translation?",
    "es": "¿Quieres que te envíe la traducción?",
    "fr": "Veux-tu que je t’envoie la traduction ?",
    "de": "Soll ich dir die Übersetzung schicken?",
    "it": "Vuoi che ti invii la traduzione?",
    "ja": "翻訳を送りましょうか？",
    "ko": "번역을 보내 드릴까요?",
    "zh": "需要我发送翻译吗？",
}


async def preparar_transcricao(
    state: AgentState, llm: LLMService | None, *, traduzir: bool, confirmou: bool
) -> AgentState:
    transcricao = state.get("ultimo_audio_agente") or ""
    try:
        Segmento(idioma="alvo", texto=transcricao)
    except ValidationError:
        return {"respostas_segmentadas": [resposta_segura(state, "apoio")]}
    respostas = (
        []
        if confirmou
        else [Resposta("texto", f'"{transcricao}"', agente_origem="apoio", voz_configurada=True)]
    )
    idioma = idioma_do_agente(state, "apoio")
    if not traduzir:
        oferta = OFERTAS_TRADUCAO.get(idioma.split("-", 1)[0])
        respostas.append(
            Resposta("texto", oferta, idioma=idioma, agente_origem="apoio", voz_configurada=True)
            if oferta
            else resposta_segura(state, "apoio")
        )
    elif llm is None:
        respostas.append(resposta_segura(state, "apoio"))
    else:
        idioma_traducao = state.get("idioma_materno", "pt-BR")
        resposta = await llm.complete(
            [
                Mensagem(
                    "system",
                    f"Traduza o texto para {idioma_traducao}. Retorne apenas a tradução, sem comentários ou marcações.",
                ),
                Mensagem("user", transcricao),
            ],
            perfil="forte",
            temperatura=0.0,
            max_tokens=800,
        )
        try:
            traducao = Segmento(idioma="materno", texto=resposta.texto)
        except ValidationError:
            respostas.append(resposta_segura(state, "apoio"))
        else:
            respostas.append(
                Resposta(
                    "texto",
                    f'"{traducao.texto}"',
                    idioma=idioma_traducao,
                    agente_origem="apoio",
                    voz_configurada=True,
                )
            )
    return {"respostas_segmentadas": respostas, "resposta_texto": None}
