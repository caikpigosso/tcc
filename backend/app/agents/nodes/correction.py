"""Nós ``detectar_erro`` e ``gerar_correcao`` (RF02)."""

import re
import unicodedata
from collections.abc import Sequence

from langchain_core.runnables import RunnableConfig
from pydantic import BaseModel, ConfigDict, ValidationError

from app.agents.language import trecho_materno
from app.agents.segments import Segmento, configuracao_ativa, idioma_do_agente
from app.agents.services import servicos
from app.agents.state import AgentState, CategoriaCorrecao, Correcao
from app.llm.base import Mensagem

_SO_SIMBOLOS_RE = re.compile(r"^[\W_]+$", re.UNICODE)
_MIN_PALAVRAS = 3
#: Quantos reparos cabem em um turno sem afogar o aluno (SPEC-RF02 §5).
#:
#: Um áudio de apresentação traz meia dúzia de escorregões; devolver todos
#: transforma a conversa em prova corrigida. Três cobre o que o aluno repetiu
#: e deixa o resto para os próximos turnos.
_MAX_CORRECOES = 3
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


class _Erro(BaseModel):
    """Um reparo proposto pelo detector."""

    model_config = ConfigDict(frozen=True, strict=True)

    trecho_original: str | None = None
    trecho_corrigido: str | None = None
    explicacao: str | None = None
    categoria: str | None = None


class _Deteccao(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True)

    tem_erro: bool
    erros: list[_Erro] | None = None
    # Forma antiga, de um erro só. Provedores ainda respondem assim de vez em
    # quando; aceitá-la evita perder a correção por causa do formato.
    trecho_original: str | None = None
    trecho_corrigido: str | None = None
    explicacao: str | None = None
    categoria: str | None = None

    def itens(self) -> list[_Erro]:
        """Os erros propostos, venham na lista nova ou na forma antiga."""
        if self.erros is not None:
            return self.erros
        return [
            _Erro(
                trecho_original=self.trecho_original,
                trecho_corrigido=self.trecho_corrigido,
                explicacao=self.explicacao,
                categoria=self.categoria,
            )
        ]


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
    "Responda SOMENTE um JSON com os campos: tem_erro (bool) e erros (lista). Cada item de "
    "erros tem trecho_original (str), trecho_corrigido (str), explicacao (str, em "
    "{idioma_materno}, 1 frase) e categoria (gramatica|ortografia|nao_nativo). Liste os erros "
    "distintos da última mensagem, do mais importante pedagogicamente para o menos, no máximo "
    "{maximo}. Em uma mensagem longa, não pare no primeiro: cubra as tentativas diferentes que "
    "o aluno fez. Cada item cita uma parte diferente da mensagem — trechos não podem se "
    "sobrepor nem repetir o mesmo reparo. Se não houver erro, retorne tem_erro=false e erros=[]."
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


def _sem_correcao() -> AgentState:
    return {"tem_erro": False, "correcoes": []}


def _validar(
    item: _Erro, state: AgentState, texto_normalizado: str, bilingue: bool
) -> Correcao | None:
    """Aplica a um erro as guardas do SPEC-RF02 §7 e §10.

    Devolve ``None`` para descartar **só este** item: um trecho inventado pelo
    detector não pode levar junto os reparos legítimos do mesmo turno.
    """
    if item.categoria == "pronuncia":
        return None  # §7: o STT entrega texto, não evidência acústica.
    original = (item.trecho_original or "").strip()
    corrigido = (item.trecho_corrigido or "").strip()
    if not corrigido:
        return None
    if re.sub(r"\s+", "", original) == re.sub(r"\s+", "", corrigido):
        return None
    if trecho_materno(
        original, state.get("idioma_materno", "pt-BR"), state.get("idioma_alvo", "en")
    ):
        return None
    trecho = _normalizar_trecho(original)
    if not trecho:
        return None
    inicio = r"(?<!\w)" if trecho[:1].isalnum() else ""
    fim = r"(?!\w)" if trecho[-1:].isalnum() else ""
    if not re.search(inicio + re.escape(trecho) + fim, texto_normalizado):
        return None
    correcao = Correcao(
        trecho_original=original,
        trecho_corrigido=corrigido,
        explicacao=(item.explicacao or "").strip(),
        categoria=_CATEGORIAS.get(item.categoria or "", "gramatica"),
    )
    if bilingue:
        try:
            for parte in (original, correcao.trecho_corrigido, correcao.explicacao):
                if parte:
                    Segmento(idioma="alvo", texto=parte)
        except ValidationError:
            return None
    return correcao


async def detectar_erro(state: AgentState, config: RunnableConfig | None = None) -> AgentState:
    """Consulta o LLM (perfil forte) para detectar os erros da mensagem do aluno."""
    texto = state.get("mensagem_texto", "") or ""
    if state.get("modo") == "proativo" or not deve_analisar(texto):
        return _sem_correcao()

    llm = servicos(config).get("llm")
    if llm is None:
        return _sem_correcao()

    prompt = _PROMPT_SISTEMA.format(
        idioma_alvo=state.get("idioma_alvo", "en"),
        idioma_materno=state.get("idioma_materno", "pt-BR"),
        maximo=_MAX_CORRECOES,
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
        max_tokens=700,
    )
    try:
        dado = _Deteccao.model_validate_json(resp.texto)
    except ValidationError:
        return _sem_correcao()

    if not dado.tem_erro:
        return _sem_correcao()

    texto_normalizado = _normalizar_trecho(texto)
    bilingue = configuracao_ativa(state) is not None
    correcoes: list[Correcao] = []
    aceitos: list[str] = []
    for item in dado.itens():
        correcao = _validar(item, state, texto_normalizado, bilingue)
        if correcao is None:
            continue
        trecho = _normalizar_trecho(correcao.trecho_original)
        # Dois reparos sobre o mesmo pedaço da frase viram repetição no bloco.
        if any(trecho in outro or outro in trecho for outro in aceitos):
            continue
        aceitos.append(trecho)
        correcoes.append(correcao)
        if len(correcoes) == _MAX_CORRECOES:
            break

    if not correcoes:
        return _sem_correcao()
    return {"tem_erro": True, "correcoes": correcoes}


def formatar_correcao(correcoes: Sequence[Correcao], idioma_materno: str = "pt-BR") -> str:
    """Bloco de correção padronizado (SPEC-RF02 §4).

    Um único bloco por turno, com um reparo por parágrafo: o aluno lê o título
    uma vez e distingue cada erro sem receber várias mensagens seguidas.
    """
    rotulos = _ROTULOS.get(idioma_materno.split("-", 1)[0].lower())
    if not rotulos:
        return "\n".join(f'✏️ "{c.trecho_original}" → "{c.trecho_corrigido}"' for c in correcoes)
    titulo, original, corrigido = rotulos
    blocos = []
    for c in correcoes:
        linhas = [f'{original}: "{c.trecho_original}"', f'{corrigido}: "{c.trecho_corrigido}"']
        if c.explicacao:
            linhas.append(c.explicacao)
        blocos.append("\n".join(linhas))
    return titulo + "\n" + "\n\n".join(blocos)


async def gerar_correcao(state: AgentState, config: RunnableConfig | None = None) -> AgentState:
    """Transforma a ``Correcao`` em texto pronto para envio."""
    correcoes = state.get("correcoes") or []
    if not state.get("tem_erro") or not correcoes:
        return {"correcao_texto": None}
    return {"correcao_texto": formatar_correcao(correcoes, idioma_do_agente(state, "correcao"))}
