"""Rotas /materiais: URLs de contexto do aluno (RF05).

O ``POST`` responde ``202 Accepted`` com o material em ``processando`` e joga o
pipeline pesado (crawler → chunks → embeddings → pgvector) para segundo plano,
porque baixar e vetorizar a página não cabe no tempo de um request.
"""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, status
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas import MaterialIn, MaterialOut
from app.auth.deps import CurrentUser
from app.db import MaterialContexto, StatusMaterial, get_session
from app.rag import criar_rag_do_usuario
from app.rag.retriever import descricao_do_rotulo, rotulo_processando

log = logging.getLogger(__name__)

router = APIRouter(prefix="/materiais", tags=["materiais"])


def _texto_status(status: object) -> str:
    """Valor do enum de status, venha ele como membro ou já como string.

    A listagem agrega com ``max(status)``, e aí o SQLite devolve a string crua
    enquanto o PostgreSQL devolve o membro do enum.
    """
    return str(getattr(status, "value", status))


def _titulo_visivel(status: object, titulo: str | None) -> str | None:
    """Título para o dashboard.

    Material ``processado`` tem em ``titulo`` o título real da página. Nos demais
    a coluna guarda o rótulo de controle do pipeline (``processando:2``,
    ``erro:nao_html``), que não é para olho humano: vira a descrição da falha, ou
    ``None`` quando não há o que dizer além do próprio status.
    """
    if _texto_status(status) == StatusMaterial.PROCESSADO.value:
        return titulo
    return descricao_do_rotulo(titulo)


async def processar_material(usuario_id: str, url: str) -> None:
    """Executa o pipeline de RAG depois da resposta (``BackgroundTasks``).

    O ``RAGService`` já trata as falhas previsíveis marcando o material como
    ``erro``; o ``try`` aqui é a última rede de segurança para o processamento
    em segundo plano nunca derrubar o worker.
    """
    try:
        rag = await criar_rag_do_usuario(usuario_id)
        await rag.registrar_url(usuario_id, url)
    except Exception:
        log.exception("Falha inesperada ao processar material do usuário %s.", usuario_id)


@router.get("", response_model=list[MaterialOut])
async def listar(
    usuario: CurrentUser, session: Annotated[AsyncSession, Depends(get_session)]
) -> list[MaterialOut]:
    """Lista os materiais do aluno — uma linha por URL, não por chunk.

    Cada URL vira N linhas em ``materiais_contexto`` (uma por chunk), então a
    listagem agrupa por ``url_origem``. Como o registro sempre substitui o
    material inteiro da URL, todos os chunks compartilham título e status e os
    agregados abaixo são determinísticos.
    """
    stmt = (
        select(
            MaterialContexto.url_origem,
            func.max(MaterialContexto.titulo),
            func.max(MaterialContexto.status),
            func.min(MaterialContexto.criado_em),
        )
        .where(MaterialContexto.usuario_id == usuario.id)
        .group_by(MaterialContexto.url_origem)
        .order_by(func.min(MaterialContexto.criado_em).desc())
    )
    linhas = (await session.execute(stmt)).all()
    return [
        MaterialOut(
            url_origem=u, titulo=_titulo_visivel(s, t), status=_texto_status(s), criado_em=c
        )
        for u, t, s, c in linhas
    ]


@router.post("", response_model=MaterialOut, status_code=status.HTTP_202_ACCEPTED)
async def adicionar(
    dados: MaterialIn,
    usuario: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_session)],
    tarefas: BackgroundTasks,
) -> MaterialOut:
    """Aceita a URL, devolve o material em ``processando`` e enfileira o pipeline.

    Reenviar uma URL já cadastrada a reprocessa: as linhas antigas saem antes do
    novo placeholder, tanto para não violar a ``UniqueConstraint(usuario_id,
    url_origem, chunk_indice)`` quanto para a URL nunca ficar com dois estados.

    O placeholder nasce com o rótulo de controle ``processando:0`` — nenhuma
    retomada ainda. É esse rótulo que o job do scheduler troca (por
    ``processando:1``, ``processando:2``…) para reservar o material antes de
    reprocessá-lo, e ele precisa ter o mesmo formato venha a URL da API ou do
    WhatsApp.
    """
    await session.execute(
        delete(MaterialContexto).where(
            MaterialContexto.usuario_id == usuario.id,
            MaterialContexto.url_origem == dados.url,
        )
    )
    material = MaterialContexto(
        usuario_id=usuario.id,
        url_origem=dados.url,
        titulo=rotulo_processando(),
        chunk_indice=0,
        conteudo_extraido="",
        status=StatusMaterial.PROCESSANDO,
    )
    session.add(material)
    await session.commit()
    await session.refresh(material)
    tarefas.add_task(processar_material, usuario.id, dados.url)
    return MaterialOut(
        url_origem=material.url_origem,
        titulo=_titulo_visivel(material.status, material.titulo),
        status=material.status.value,
        criado_em=material.criado_em,
    )
