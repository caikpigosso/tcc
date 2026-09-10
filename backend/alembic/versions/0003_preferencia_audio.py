"""Preferência de áudio do aluno: coluna usuarios.preferencia_audio (RF01 §4, RF04 §7).

Revision ID: 0003
Revises: 0002
Create Date: 2026-09-10

O aluno passa a poder pedir que o tutor responda em áudio mesmo quando ele escreve.
Alunos já cadastrados continuam recebendo texto: o ``server_default`` preenche as
linhas existentes com ``false``.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "usuarios",
        sa.Column(
            "preferencia_audio",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )


def downgrade() -> None:
    op.drop_column("usuarios", "preferencia_audio")
