"""Identidades de agente por aluno (ADR-010).

Todo aluno tem um roteador e ao menos um agente de estudo. As identidades
padrão nascem sob demanda — no primeiro acesso ao painel ou no primeiro turno —
e não disparam contato nem chamada paga: são apenas linhas no banco.

O agente devolvido por `garantir_identidades` é o destino legado, aquele a que
as sessões, mensagens e materiais anteriores à ADR-010 pertencem.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import AgenteEstudo, TipoAgente, Usuario

NOME_ESTUDO = "Professor"
IDENTIFICADOR_ESTUDO = "professor"
NOME_ROTEADOR = "Recepção"
IDENTIFICADOR_ROTEADOR = "recepcao"


async def listar(session: AsyncSession, usuario_id: str) -> list[AgenteEstudo]:
    """Agentes do aluno, do mais antigo para o mais novo."""
    stmt = (
        select(AgenteEstudo)
        .where(AgenteEstudo.usuario_id == usuario_id)
        .order_by(AgenteEstudo.criado_em, AgenteEstudo.id)
    )
    return list((await session.scalars(stmt)).all())


async def garantir_identidades(session: AsyncSession, usuario: Usuario) -> AgenteEstudo:
    """Cria as identidades padrão que faltarem e devolve o agente de estudo legado.

    Idempotente: chamar de novo não duplica nada. O roteador fala o idioma
    materno do aluno; o professor legado, o idioma que o aluno já estudava.
    """
    existentes = await listar(session, usuario.id)
    de_estudo = [a for a in existentes if a.tipo is TipoAgente.ESTUDO]
    estudo = next((a for a in de_estudo if a.ativo), None) or next(iter(de_estudo), None)

    if estudo is None:
        estudo = AgenteEstudo(
            usuario_id=usuario.id,
            nome=NOME_ESTUDO,
            identificador=IDENTIFICADOR_ESTUDO,
            idioma=usuario.idioma_alvo,
            tipo=TipoAgente.ESTUDO,
        )
        session.add(estudo)

    if not any(a.tipo is TipoAgente.ROTEADOR for a in existentes):
        session.add(
            AgenteEstudo(
                usuario_id=usuario.id,
                nome=NOME_ROTEADOR,
                identificador=IDENTIFICADOR_ROTEADOR,
                idioma=usuario.idioma_materno,
                tipo=TipoAgente.ROTEADOR,
            )
        )

    await session.flush()
    return estudo
