"""Nó ``registrar_url`` (RF05)."""

import logging
from functools import partial
from typing import Any

from langchain_core.runnables import RunnableConfig

from app.agents.services import servicos, tarefas_padrao
from app.agents.state import AgentState

MSG_SEM_URL = "Não encontrei um link na sua mensagem. Pode reenviar?"
MSG_CONFIRMACAO = "Recebi o link! Vou ler e já uso na nossa próxima conversa."
#: Sem serviço de RAG não há o que confirmar: prometer a leitura seria mentir.
MSG_SEM_RAG = (
    "Recebi seu link, mas não consigo guardá-lo agora — a leitura de materiais está "
    "indisponível. Pode me mandar de novo mais tarde?"
)

log = logging.getLogger(__name__)


async def registrar_url(state: AgentState, config: RunnableConfig | None = None) -> dict[str, Any]:
    """Confirma na hora e deixa a indexação da URL para segundo plano (SPEC-RF05 §5).

    O pipeline de RAG (crawler → chunks → embeddings → pgvector) leva dezenas de
    segundos; esperá-lo aqui seguraria a confirmação do aluno no WhatsApp por
    todo esse tempo. Por isso o nó **submete** o trabalho ao executor de tarefas
    e responde na sequência — nenhum ``await`` do resultado.

    O nó segue puro: não abre task, não toca rede nem banco. Quem dispara,
    guarda a referência e vigia a exceção é o serviço ``tarefas`` (padrão em
    ``services.tarefas_padrao``). Falha na indexação não volta para a conversa:
    o ``RAGService`` grava o material com ``status='erro'`` para o dashboard e o
    executor registra a exceção em log.
    """
    url = state.get("url_enviada")
    if not url:
        return {"resposta_texto": MSG_SEM_URL}
    disponiveis = servicos(config)
    rag = disponiveis.get("rag")
    if rag is None:
        log.warning("Turno sem serviço de RAG; a URL do aluno não foi registrada.")
        return {"resposta_texto": MSG_SEM_RAG}
    usuario_id = state["usuario_id"]
    executor = disponiveis.get("tarefas") or tarefas_padrao()
    executor.submeter(
        partial(rag.registrar_url, usuario_id, url), nome=f"registrar_url:{usuario_id}"
    )
    return {"resposta_texto": MSG_CONFIRMACAO}
