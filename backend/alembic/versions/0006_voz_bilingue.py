import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("usuarios", sa.Column("configuracao_voz_json", sa.Text(), nullable=True))
    op.add_column("mensagens", sa.Column("idioma", sa.String(10), nullable=True))
    op.add_column("mensagens", sa.Column("agente_origem", sa.String(20), nullable=True))


def downgrade() -> None:
    op.drop_column("mensagens", "agente_origem")
    op.drop_column("mensagens", "idioma")
    op.drop_column("usuarios", "configuracao_voz_json")
