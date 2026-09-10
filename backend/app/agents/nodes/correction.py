"""Nós ``detectar_erro`` e ``gerar_correcao`` (RF02)."""

import json
import re
from typing import Any, cast

from langchain_core.runnables import RunnableConfig

from app.agents.services import servicos
from app.agents.state import AgentState, CategoriaCorrecao, Correcao
from app.llm.base import Mensagem

_SO_SIMBOLOS_RE = re.compile(r"^[\W_]+$", re.UNICODE)
_MIN_PALAVRAS = 3

_CATEGORIAS = {"gramatica", "ortografia", "nao_nativo", "pronuncia"}

_PROMPT_SISTEMA = (
    "Você é um professor de {idioma_alvo}. Analise a frase do aluno e verifique se há erro "
    "gramatical, ortográfico ou construção não nativa. Ignore informalidade aceitável. "
    "Responda SOMENTE um JSON com os campos: tem_erro (bool), trecho_original (str|null), "
    "trecho_corrigido (str|null), explicacao (str|null, em {idioma_materno}, 1 frase), "
    "categoria (gramatica|ortografia|nao_nativo|pronuncia|null). Se houver vários erros, "
    "escolha o mais importante pedagogicamente."
)


def deve_analisar(texto: str) -> bool:
    """Guarda de custo: não analisa mensagens curtas, vazias ou só símbolos/emoji."""
    t = texto.strip()
    if not t or _SO_SIMBOLOS_RE.match(t):
        return False
    return len(t.split()) >= _MIN_PALAVRAS


async def detectar_erro(state: AgentState, config: RunnableConfig | None = None) -> dict[str, Any]:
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
    resp = await llm.complete(
        [Mensagem("system", prompt), Mensagem("user", texto)],
        perfil="forte",
        json_mode=True,
        temperatura=0.0,
        max_tokens=300,
    )
    try:
        dado = json.loads(resp.texto)
    except json.JSONDecodeError:
        return {"tem_erro": False, "correcao": None}

    if not dado.get("tem_erro"):
        return {"tem_erro": False, "correcao": None}

    categoria = str(dado.get("categoria") or "gramatica")
    if categoria not in _CATEGORIAS:
        categoria = "gramatica"
    correcao = Correcao(
        trecho_original=str(dado.get("trecho_original") or texto),
        trecho_corrigido=str(dado.get("trecho_corrigido") or ""),
        explicacao=str(dado.get("explicacao") or ""),
        categoria=cast(CategoriaCorrecao, categoria),
    )
    if not correcao.trecho_corrigido:
        return {"tem_erro": False, "correcao": None}
    return {"tem_erro": True, "correcao": correcao}


def formatar_correcao(c: Correcao) -> str:
    """Bloco de correção padronizado (SPEC-RF02 §4)."""
    linhas = [
        "✏️ Correção",
        f'Você disse: "{c.trecho_original}"',
        f'Mais natural: "{c.trecho_corrigido}"',
    ]
    if c.explicacao:
        linhas.append(c.explicacao)
    return "\n".join(linhas)


async def gerar_correcao(state: AgentState, config: RunnableConfig | None = None) -> dict[str, Any]:
    """Transforma a ``Correcao`` em texto pronto para envio."""
    c = state.get("correcao")
    if not state.get("tem_erro") or c is None:
        return {"correcao_texto": None}
    return {"correcao_texto": formatar_correcao(c)}
