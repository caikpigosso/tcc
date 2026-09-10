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

log = logging.getLogger(__name__)

router = APIRouter(prefix="/materiais", tags=["materiais"])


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
        MaterialOut(url_origem=u, titulo=t, status=str(getattr(s, "value", s)), criado_em=c)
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
        titulo=material.titulo,
        status=material.status.value,
        criado_em=material.criado_em,
    )
