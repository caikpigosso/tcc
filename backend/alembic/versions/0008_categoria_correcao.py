"""Coluna ``mensagens.categoria_correcao``, prevista na ADR-009.

Revision ID: 0008
Revises: 0007
Create Date: 2026-09-11

A coluna entrou no modelo sem migration correspondente. O efeito só aparece no
Postgres: a suíte roda sobre SQLite criado por ``Base.metadata.create_all``, que
monta o esquema a partir do próprio modelo e portanto nunca diverge dele. Em
produção, toda leitura de histórico passou a falhar com
``UndefinedColumnError: column mensagens.categoria_correcao does not exist``,
porque o ``SELECT`` que o ORM gera lista todas as colunas mapeadas.

Anulável e sem preenchimento retroativo: a categoria é derivada da correção no
momento em que ela acontece, e as mensagens antigas não têm de onde tirá-la.
Classificar histórico com um LLM custaria dinheiro e inventaria rótulo.
"""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("mensagens", sa.Column("categoria_correcao", sa.String(20), nullable=True))


def downgrade() -> None:
    op.drop_column("mensagens", "categoria_correcao")
