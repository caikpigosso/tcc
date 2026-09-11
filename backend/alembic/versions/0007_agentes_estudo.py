"""Agentes de estudo independentes com roteador no mesmo canal (ADR-010).

Revision ID: 0007
Revises: 0006
Create Date: 2026-09-11

A migração é aditiva e não envia mensagem nem gera chamada paga: cria tabelas,
preenche colunas e nada mais. O contato proativo continua dependendo de um
agendamento autorizado.

A ordem importa:

1. **`agentes_estudo` primeiro.** Todas as demais tabelas apontam para ela, e o
   par ``(usuario_id, id)`` é único justamente para que as chaves estrangeiras
   compostas das outras tabelas não consigam atravessar o limite de um aluno —
   referenciar um agente de outro dono passa a ser impossível no banco, não
   apenas desaconselhado no código.

2. **Um agente legado por aluno que já tem sessão.** `sessoes_estudo.agente_id`
   nasce anulável, recebe o agente legado do próprio dono e só então vira
   obrigatória. Assim nenhuma sessão existente é perdida ou relabelada: o
   histórico inteiro do aluno passa a pertencer ao professor que ele já tinha.
   O roteador é criado junto, calado.

3. **As tabelas que dependem do escopo da sessão por último.** `convites_estudo`
   e `memorias_sessao` referenciam ``(usuario_id, agente_id, id)`` de
   ``sessoes_estudo``, o que exige a constraint de unicidade criada no passo 2.

`memorias_sessao` é a unidade de resumo da ADR-009, já nascendo com a identidade
do agente. A coluna de vetor só existe onde o pgvector está instalado; a busca
semântica sobre resumos (entrega 3 da ADR-009) cria o índice HNSW depois, quando
o limiar de similaridade for recalibrado sobre resumos reais.
"""

import sqlalchemy as sa
from alembic import op

try:  # pgvector é opcional fora do Postgres do projeto
    from pgvector.sqlalchemy import Vector
except ImportError:  # pragma: no cover
    Vector = None  # type: ignore[assignment,misc]

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

NOME_ESTUDO = "Professor"
IDENTIFICADOR_ESTUDO = "professor"
NOME_ROTEADOR = "Recepção"
IDENTIFICADOR_ROTEADOR = "recepcao"


def upgrade() -> None:
    op.create_table(
        "agentes_estudo",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "usuario_id",
            sa.String(36),
            sa.ForeignKey("usuarios.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("nome", sa.String(150), nullable=False),
        sa.Column("identificador", sa.String(64), nullable=False),
        sa.Column("idioma", sa.String(10), nullable=False),
        sa.Column("tipo", sa.String(20), nullable=False, server_default="estudo"),
        sa.Column("ativo", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("configuracao_voz_json", sa.Text(), nullable=True),
        sa.Column("criado_em", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("usuario_id", "id", name="uq_agente_dono"),
        sa.UniqueConstraint("usuario_id", "identificador", name="uq_agente_identificador"),
    )
    op.create_index(
        "uq_agente_nome", "agentes_estudo", ["usuario_id", sa.text("lower(nome)")], unique=True
    )
    op.create_index(
        "uq_agente_roteador",
        "agentes_estudo",
        ["usuario_id"],
        unique=True,
        postgresql_where=sa.text("tipo = 'roteador'"),
    )

    # ---- agente legado: um professor e um roteador para cada aluno já cadastrado
    op.execute(
        f"""
        INSERT INTO agentes_estudo (id, usuario_id, nome, identificador, idioma, tipo, ativo)
        SELECT md5(random()::text || u.id), u.id,
               '{NOME_ESTUDO}', '{IDENTIFICADOR_ESTUDO}', u.idioma_alvo, 'estudo', true
        FROM usuarios u
        """
    )
    op.execute(
        f"""
        INSERT INTO agentes_estudo (id, usuario_id, nome, identificador, idioma, tipo, ativo)
        SELECT md5(random()::text || u.id || 'r'), u.id,
               '{NOME_ROTEADOR}', '{IDENTIFICADOR_ROTEADOR}', u.idioma_materno, 'roteador', true
        FROM usuarios u
        """
    )

    # ---- sessões passam a apontar para o agente legado do próprio dono
    op.add_column("sessoes_estudo", sa.Column("agente_id", sa.String(36), nullable=True))
    op.execute(
        """
        UPDATE sessoes_estudo s
        SET agente_id = a.id
        FROM agentes_estudo a
        WHERE a.usuario_id = s.usuario_id AND a.tipo = 'estudo'
        """
    )
    op.alter_column("sessoes_estudo", "agente_id", nullable=False)
    op.create_unique_constraint(
        "uq_sessao_escopo", "sessoes_estudo", ["usuario_id", "agente_id", "id"]
    )
    op.create_foreign_key(
        "fk_sessao_agente_dono",
        "sessoes_estudo",
        "agentes_estudo",
        ["usuario_id", "agente_id"],
        ["usuario_id", "id"],
    )
    op.create_index(
        "idx_sessoes_agente", "sessoes_estudo", ["usuario_id", "agente_id", "data_agendada"]
    )

    op.create_table(
        "roteamento_conversas",
        sa.Column(
            "usuario_id",
            sa.String(36),
            sa.ForeignKey("usuarios.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("canal", sa.String(30), primary_key=True, server_default="whatsapp"),
        sa.Column("agente_ativo_id", sa.String(36), nullable=True),
        sa.Column("versao", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("atualizado_em", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("processamento_token", sa.String(36), nullable=True),
        sa.Column("processamento_ate", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["usuario_id", "agente_ativo_id"],
            ["agentes_estudo.usuario_id", "agentes_estudo.id"],
            name="fk_rota_agente_dono",
        ),
    )

    op.create_table(
        "agentes_materiais",
        sa.Column("usuario_id", sa.String(36), primary_key=True),
        sa.Column("agente_id", sa.String(36), primary_key=True),
        sa.Column("url_origem", sa.String(500), primary_key=True),
        sa.ForeignKeyConstraint(
            ["usuario_id", "agente_id"],
            ["agentes_estudo.usuario_id", "agentes_estudo.id"],
            ondelete="CASCADE",
            name="fk_material_agente_dono",
        ),
    )
    # Material já cadastrado pertence ao professor legado, não a todos os agentes.
    op.execute(
        """
        INSERT INTO agentes_materiais (usuario_id, agente_id, url_origem)
        SELECT DISTINCT m.usuario_id, a.id, m.url_origem
        FROM materiais_contexto m
        JOIN agentes_estudo a ON a.usuario_id = m.usuario_id AND a.tipo = 'estudo'
        """
    )

    op.create_table(
        "convites_estudo",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("usuario_id", sa.String(36), nullable=False),
        sa.Column("canal", sa.String(30), nullable=False, server_default="whatsapp"),
        sa.Column("agente_id", sa.String(36), nullable=False),
        sa.Column("sessao_id", sa.String(36), nullable=False, unique=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="reservado"),
        sa.Column("whatsapp_message_id", sa.String(100), nullable=True, unique=True),
        sa.Column("confirmado_em", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expira_em", sa.DateTime(timezone=True), nullable=True),
        sa.Column("criado_em", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.ForeignKeyConstraint(
            ["usuario_id", "agente_id", "sessao_id"],
            ["sessoes_estudo.usuario_id", "sessoes_estudo.agente_id", "sessoes_estudo.id"],
            ondelete="CASCADE",
            name="fk_convite_sessao_escopo",
        ),
    )
    # Um único convite aguardando resposta por aluno/canal: sem rajada de convites.
    op.create_index(
        "uq_convite_pendente",
        "convites_estudo",
        ["usuario_id", "canal"],
        unique=True,
        postgresql_where=sa.text("status IN ('reservado', 'enviado')"),
    )

    op.create_table(
        "memorias_sessao",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("usuario_id", sa.String(36), nullable=False),
        sa.Column("agente_id", sa.String(36), nullable=False),
        sa.Column("sessao_id", sa.String(36), nullable=False, unique=True),
        sa.Column("resumo", sa.Text(), nullable=False, server_default=""),
        sa.Column("status", sa.String(20), nullable=False, server_default="pendente"),
        sa.Column("tentativas", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("criado_em", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("atualizado_em", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.ForeignKeyConstraint(
            ["usuario_id", "agente_id", "sessao_id"],
            ["sessoes_estudo.usuario_id", "sessoes_estudo.agente_id", "sessoes_estudo.id"],
            ondelete="CASCADE",
            name="fk_memoria_sessao_escopo",
        ),
    )
    op.create_index(
        "idx_memoria_agente", "memorias_sessao", ["usuario_id", "agente_id", "criado_em"]
    )
    if Vector is not None:
        op.add_column("memorias_sessao", sa.Column("vetor_embedding", Vector(1024), nullable=True))


def downgrade() -> None:
    op.drop_table("memorias_sessao")
    op.drop_index("uq_convite_pendente", table_name="convites_estudo")
    op.drop_table("convites_estudo")
    op.drop_table("agentes_materiais")
    op.drop_table("roteamento_conversas")
    op.drop_index("idx_sessoes_agente", table_name="sessoes_estudo")
    op.drop_constraint("fk_sessao_agente_dono", "sessoes_estudo", type_="foreignkey")
    op.drop_constraint("uq_sessao_escopo", "sessoes_estudo", type_="unique")
    op.drop_column("sessoes_estudo", "agente_id")
    op.drop_index("uq_agente_roteador", table_name="agentes_estudo")
    op.drop_index("uq_agente_nome", table_name="agentes_estudo")
    op.drop_table("agentes_estudo")
