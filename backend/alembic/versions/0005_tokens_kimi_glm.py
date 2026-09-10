"""Tokens de API do Kimi (Moonshot) e do GLM (Z.ai) — RF06.

Revision ID: 0005
Revises: 0004
Create Date: 2026-09-10

Os dois publicam endpoints compatíveis com o ``/chat/completions`` da OpenAI, e
entram na mesma tabela de credenciais dos demais provedores: token cifrado
(RNF01) mais os quatro últimos caracteres para exibição no dashboard.

Nulas por padrão — o aluno cadastra só os provedores que pretende usar.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

_COLUNAS = (
    ("token_kimi_criptografado", sa.Text()),
    ("token_glm_criptografado", sa.Text()),
    ("ultimos4_kimi", sa.String(4)),
    ("ultimos4_glm", sa.String(4)),
)


def upgrade() -> None:
    for nome, tipo in _COLUNAS:
        op.add_column("configuracoes_api", sa.Column(nome, tipo, nullable=True))


def downgrade() -> None:
    for nome, _ in reversed(_COLUNAS):
        op.drop_column("configuracoes_api", nome)
