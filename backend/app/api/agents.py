"""Rotas /agentes: cadastro e arquivamento dos professores do aluno (ADR-010)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.identity import garantir_identidades, listar
from app.api.schemas import AgenteIn, AgenteOut, AgentePatch
from app.auth.deps import CurrentUser
from app.db import AgenteEstudo, SessaoEstudo, TipoAgente, get_session

router = APIRouter(prefix="/agentes", tags=["agentes"])


async def _do_aluno(session: AsyncSession, agente_id: str, usuario_id: str) -> AgenteEstudo:
    """Carrega o agente conferindo o dono — id vindo do frontend não basta."""
    agente = await session.get(AgenteEstudo, agente_id)
    if agente is None or agente.usuario_id != usuario_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Agente não encontrado.")
    return agente


async def _tem_historico(session: AsyncSession, agente: AgenteEstudo) -> bool:
    """Qualquer sessão já vinculada ao agente conta como histórico."""
    achado = await session.scalar(
        select(SessaoEstudo.id)
        .where(
            SessaoEstudo.usuario_id == agente.usuario_id,
            SessaoEstudo.agente_id == agente.id,
        )
        .limit(1)
    )
    return achado is not None


async def _conflito_de_identidade(
    session: AsyncSession, usuario_id: str, *, nome: str, identificador: str
) -> bool:
    """Nome e identificador são únicos por aluno; o nome ignora maiúsculas."""
    achado = await session.scalar(
        select(AgenteEstudo.id)
        .where(
            AgenteEstudo.usuario_id == usuario_id,
            (func.lower(AgenteEstudo.nome) == nome.lower())
            | (AgenteEstudo.identificador == identificador),
        )
        .limit(1)
    )
    return achado is not None


@router.get("", response_model=list[AgenteOut])
async def listar_agentes(
    usuario: CurrentUser, session: Annotated[AsyncSession, Depends(get_session)]
) -> list[AgenteEstudo]:
    """Lista os agentes do aluno, criando as identidades padrão na primeira vez."""
    await garantir_identidades(session, usuario)
    await session.commit()
    return await listar(session, usuario.id)


@router.post("", response_model=AgenteOut, status_code=status.HTTP_201_CREATED)
async def criar(
    dados: AgenteIn,
    usuario: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> AgenteEstudo:
    if await _conflito_de_identidade(
        session, usuario.id, nome=dados.nome, identificador=dados.identificador
    ):
        raise HTTPException(status.HTTP_409_CONFLICT, "Já existe um agente com esse nome.")
    agente = AgenteEstudo(usuario_id=usuario.id, tipo=TipoAgente.ESTUDO, **dados.model_dump())
    session.add(agente)
    await session.commit()
    await session.refresh(agente)
    return agente


@router.patch("/{agente_id}", response_model=AgenteOut)
async def editar(
    agente_id: str,
    dados: AgentePatch,
    usuario: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> AgenteEstudo:
    """Altera nome e idioma.

    Trocar o idioma de um agente com histórico relabelaria aulas antigas, então
    é recusado: o caminho é cadastrar outro agente (ADR-010).
    """
    agente = await _do_aluno(session, agente_id, usuario.id)

    if dados.idioma is not None and dados.idioma != agente.idioma:
        if await _tem_historico(session, agente):
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "Agente com histórico não muda de idioma; cadastre outro agente.",
            )
        agente.idioma = dados.idioma

    if dados.nome is not None and dados.nome != agente.nome:
        if await _conflito_de_identidade(
            session, usuario.id, nome=dados.nome, identificador=agente.identificador
        ):
            raise HTTPException(status.HTTP_409_CONFLICT, "Já existe um agente com esse nome.")
        agente.nome = dados.nome

    await session.commit()
    await session.refresh(agente)
    return agente


@router.delete("/{agente_id}", status_code=status.HTTP_204_NO_CONTENT)
async def arquivar(
    agente_id: str,
    usuario: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> None:
    """Arquiva o agente: o histórico fica, novas seleções e convites não."""
    agente = await _do_aluno(session, agente_id, usuario.id)
    if agente.tipo is TipoAgente.ROTEADOR:
        raise HTTPException(status.HTTP_409_CONFLICT, "O roteador não pode ser arquivado.")
    agente.ativo = False
    await session.commit()
