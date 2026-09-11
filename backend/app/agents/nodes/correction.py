"""Nós ``detectar_erro`` e ``gerar_correcao`` (RF02)."""

import re
import unicodedata

from langchain_core.runnables import RunnableConfig
from pydantic import BaseModel, ConfigDict, ValidationError

from app.agents.language import trecho_materno
from app.agents.segments import Segmento, configuracao_ativa, idioma_do_agente
from app.agents.services import servicos
from app.agents.state import AgentState, CategoriaCorrecao, Correcao
from app.llm.base import Mensagem

_SO_SIMBOLOS_RE = re.compile(r"^[\W_]+$", re.UNICODE)
_MIN_PALAVRAS = 3
_ASPAS_NORMALIZADAS = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"'})

_CATEGORIAS: dict[str, CategoriaCorrecao] = {
    "gramatica": "gramatica",
    "ortografia": "ortografia",
    "nao_nativo": "nao_nativo",
}
_ROTULOS = {
    "pt": ("✏️ Correção", "Você disse", "Mais natural"),
    "en": ("✏️ Correction", "You said", "More natural"),
    "es": ("✏️ Corrección", "Dijiste", "Más natural"),
    "fr": ("✏️ Correction", "Tu as dit", "Plus naturel"),
}


class _Deteccao(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True)

    tem_erro: bool
    trecho_original: str | None = None
    trecho_corrigido: str | None = None
    explicacao: str | None = None
    categoria: str | None = None


_PROMPT_SISTEMA = (
    "Você é um professor de {idioma_alvo}. Analise SOMENTE a última mensagem do aluno e "
    "verifique se há erro gramatical, ortográfico ou construção não nativa. O histórico "
    "serve apenas para entender o contexto, nunca como fonte de trechos a corrigir. "
    "trecho_original deve ser uma citação contínua da última mensagem, sem reconstruí-la "
    "ou copiar uma frase anterior. Se não houver erro nela, retorne tem_erro=false. "
    "Ignore informalidade aceitável, elipses e perguntas de retorno compreensíveis: "
    "em uma conversa sobre personagens favoritos, 'Asta, and your favorite character?' "
    "é uma resposta seguida de pergunta elíptica, não um erro por ausência de verbo. "
    "Não transforme preferência de estilo ou uma alternativa mais curta em erro. "
    "O idioma materno do aluno é {idioma_materno}: mensagens de ajuda nesse idioma não "
    "são erros de {idioma_alvo}. Em mensagens mistas, analise somente a tentativa no idioma "
    "alvo, preservando a intenção; não traduza o trecho materno como se fosse uma correção. "
    "Se o aluno esclarece no idioma materno o que quis dizer antes, não reapresente o "
    "erro anterior nem avalie essa explicação como outra tentativa no idioma alvo. "
    "Considere a pergunta anterior do tutor: respostas breves adequadas ao contexto não "
    "precisam virar frases completas. Você recebe apenas texto, inclusive quando veio de "
    "STT: não infira erros de pronúncia nem trocas fonéticas. "
    "Responda SOMENTE um JSON com os campos: tem_erro (bool), trecho_original (str|null), "
    "trecho_corrigido (str|null), explicacao (str|null, em {idioma_materno}, 1 frase), "
    "categoria (gramatica|ortografia|nao_nativo|null). Se houver vários erros, "
    "escolha o mais importante pedagogicamente."
)


def deve_analisar(texto: str) -> bool:
    """Guarda de custo: não analisa mensagens curtas, vazias ou só símbolos/emoji."""
    t = texto.strip()
    if not t or _SO_SIMBOLOS_RE.match(t):
        return False
    return len(t.split()) >= _MIN_PALAVRAS


def _normalizar_trecho(texto: str) -> str:
    return " ".join(
        unicodedata.normalize("NFKC", texto).translate(_ASPAS_NORMALIZADAS).casefold().split()
    )


async def detectar_erro(state: AgentState, config: RunnableConfig | None = None) -> AgentState:
    """Consulta o LLM (perfil forte) para detectar erro na mensagem do aluno."""
    texto = state.get("mensagem_texto", "") or ""
    if state.get("modo") == "proativo" or not deve_analisar(texto):
        return {"tem_erro": False, "correcao": None}

    llm = servicos(config).get("llm")
    if llm is None:
        return {"tem_erro": False, "correcao": None}

    prompt = _PROMPT_SISTEMA.format(
        idioma_alvo=state.get("idioma_alvo", "en"),
        idioma_materno=state.get("idioma_materno", "pt-BR"),
    )
    if configuracao_ativa(state) is not None:
        prompt += f" A explicação da correção deve ser escrita em {idioma_do_agente(state, 'correcao')}. Preserve as citações literais no idioma original. Não inclua marcações ou tags de voz."
    mensagens = [Mensagem("system", prompt)]
    for turno in (state.get("historico") or [])[-4:]:
        mensagens.append(Mensagem("user" if turno.papel == "aluno" else "assistant", turno.texto))
    mensagens.append(Mensagem("user", texto))
    resp = await llm.complete(
        mensagens,
        perfil="forte",
        json_mode=True,
        temperatura=0.0,
        max_tokens=300,
    )
    try:
        dado = _Deteccao.model_validate_json(resp.texto)
    except ValidationError:
        return {"tem_erro": False, "correcao": None}

    if not dado.tem_erro or dado.categoria == "pronuncia":
        return {"tem_erro": False, "correcao": None}

    original = (dado.trecho_original or "").strip()
    corrigido = (dado.trecho_corrigido or "").strip()
    if re.sub(r"\s+", "", original) == re.sub(r"\s+", "", corrigido) or trecho_materno(
        original, state.get("idioma_materno", "pt-BR"), state.get("idioma_alvo", "en")
    ):
        return {"tem_erro": False, "correcao": None}
    trecho = _normalizar_trecho(original)
    inicio = r"(?<!\w)" if trecho[:1].isalnum() else ""
    fim = r"(?!\w)" if trecho[-1:].isalnum() else ""
    if not trecho or not re.search(inicio + re.escape(trecho) + fim, _normalizar_trecho(texto)):
        return {"tem_erro": False, "correcao": None}

    correcao = Correcao(
        trecho_original=original,
        trecho_corrigido=corrigido,
        explicacao=(dado.explicacao or "").strip(),
        categoria=_CATEGORIAS.get(dado.categoria or "", "gramatica"),
    )
    if not correcao.trecho_corrigido:
        return {"tem_erro": False, "correcao": None}
    if configuracao_ativa(state) is not None:
        try:
            for trecho_limpo in (original, correcao.trecho_corrigido, correcao.explicacao):
                if trecho_limpo:
                    Segmento(idioma="alvo", texto=trecho_limpo)
        except ValidationError:
            return {"tem_erro": False, "correcao": None}
    return {"tem_erro": True, "correcao": correcao}


def formatar_correcao(c: Correcao, idioma_materno: str = "pt-BR") -> str:
    """Bloco de correção padronizado (SPEC-RF02 §4)."""
    rotulos = _ROTULOS.get(idioma_materno.split("-", 1)[0].lower())
    if rotulos:
        titulo, original, corrigido = rotulos
        linhas = [
            titulo,
            f'{original}: "{c.trecho_original}"',
            f'{corrigido}: "{c.trecho_corrigido}"',
        ]
    else:
        linhas = [f'✏️ "{c.trecho_original}" → "{c.trecho_corrigido}"']
    if c.explicacao:
        linhas.append(c.explicacao)
    return "\n".join(linhas)


async def gerar_correcao(state: AgentState, config: RunnableConfig | None = None) -> AgentState:
    """Transforma a ``Correcao`` em texto pronto para envio."""
    c = state.get("correcao")
    if not state.get("tem_erro") or c is None:
        return {"correcao_texto": None}
    return {"correcao_texto": formatar_correcao(c, idioma_do_agente(state, "correcao"))}
