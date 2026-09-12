"""Alinha as tabelas de agente ao modelo: NOT NULL e domínio dos enums.

Revision ID: 0009
Revises: 0008
Create Date: 2026-09-11

A 0007 criou as tabelas da ADR-010 com duas frouxidões em relação ao modelo:

1. **``criado_em``/``atualizado_em`` ficaram anuláveis.** O ``server_default``
   preenche sempre, então nada quebrou — mas o modelo declara ``nullable=False``
   e o banco aceitava ``NULL``. Um ``INSERT`` fora do ORM abriria o buraco.

2. **Os enums viraram ``VARCHAR`` sem restrição.** O modelo usa
   ``Enum(..., native_enum=False)``, que no Postgres é ``VARCHAR`` *mais* um
   ``CHECK``. Sem o ``CHECK``, ``status='qualquer_coisa'`` entraria no banco e
   só estouraria na leitura, ao virar membro do enum em Python.

As tabelas nasceram na 0007 e o preenchimento acontece pelo ORM, então o
``UPDATE`` defensivo antes de cada ``ALTER`` deve afetar zero linhas. Ele existe
porque uma linha órfã faria o ``ALTER`` falhar no meio da migração.

Comparar o modelo com o banco migrado continua acusando ``modify_type`` nessas
colunas: um ``Enum`` não nativo é refletido como ``VARCHAR`` e o autogenerate não
consegue reconhecê-lo de volta. Isso é ruído esperado, não divergência.
"""

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

#: ``(tabela, coluna)`` que o modelo declara obrigatórias.
CARIMBOS: tuple[tuple[str, str], ...] = (
    ("agentes_estudo", "criado_em"),
    ("convites_estudo", "criado_em"),
    ("memorias_sessao", "criado_em"),
    ("memorias_sessao", "atualizado_em"),
    ("roteamento_conversas", "atualizado_em"),
)

#: ``(nome, tabela, coluna, valores)`` — o nome segue o do ``Enum`` no modelo,
#: que é como o SQLAlchemy batiza o ``CHECK`` de um enum não nativo.
DOMINIOS: tuple[tuple[str, str, str, tuple[str, ...]], ...] = (
    ("tipoagente", "agentes_estudo", "tipo", ("estudo", "roteador")),
    (
        "statusconvite",
        "convites_estudo",
        "status",
        ("reservado", "enviado", "aceito", "recusado", "expirado", "falhou"),
    ),
    ("statusmemoria", "memorias_sessao", "status", ("pendente", "pronta", "erro")),
)


def upgrade() -> None:
    for tabela, coluna in CARIMBOS:
        op.execute(f"UPDATE {tabela} SET {coluna} = now() WHERE {coluna} IS NULL")  # noqa: S608
        op.alter_column(tabela, coluna, existing_type=sa.DateTime(timezone=True), nullable=False)

    for nome, tabela, coluna, valores in DOMINIOS:
        lista = ", ".join(f"'{v}'" for v in valores)
        op.create_check_constraint(nome, tabela, f"{coluna} IN ({lista})")


def downgrade() -> None:
    for nome, tabela, _coluna, _valores in DOMINIOS:
        op.drop_constraint(nome, tabela, type_="check")

    for tabela, coluna in CARIMBOS:
        op.alter_column(tabela, coluna, existing_type=sa.DateTime(timezone=True), nullable=True)
