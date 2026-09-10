"""Esquema inicial: usuarios, configuracoes_api, sessoes_estudo, mensagens, materiais_contexto.

Revision ID: 0001
Revises:
Create Date: 2026-09-10
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    status_sessao = sa.Enum(
        "pendente", "em_andamento", "concluida", "cancelada", "expirada", name="status_sessao"
    )
    remetente = sa.Enum("aluno", "agente", name="remetente")
    tipo_conteudo = sa.Enum("texto", "audio", "correcao", name="tipo_conteudo")
    status_material = sa.Enum("processando", "processado", "erro", name="status_material")

    op.create_table(
        "usuarios",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("nome", sa.String(150), nullable=False),
        sa.Column("telefone_whatsapp", sa.String(20), nullable=False, unique=True),
        sa.Column("email", sa.String(150), nullable=False, unique=True),
        sa.Column("senha_hash", sa.String(255), nullable=False),
        sa.Column("idioma_alvo", sa.String(10), nullable=False, server_default="en"),
        sa.Column("idioma_materno", sa.String(10), nullable=False, server_default="pt-BR"),
        sa.Column(
            "fuso_horario", sa.String(64), nullable=False, server_default="America/Campo_Grande"
        ),
        sa.Column(
            "criado_em", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index("idx_telefone_whatsapp", "usuarios", ["telefone_whatsapp"])

    op.create_table(
        "configuracoes_api",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "usuario_id",
            sa.String(36),
            sa.ForeignKey("usuarios.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column("token_openai_criptografado", sa.Text),
        sa.Column("token_anthropic_criptografado", sa.Text),
        sa.Column("token_deepseek_criptografado", sa.Text),
        sa.Column("token_elevenlabs_criptografado", sa.Text),
        sa.Column("token_fishaudio_criptografado", sa.Text),
        sa.Column("ultimos4_openai", sa.String(4)),
        sa.Column("ultimos4_anthropic", sa.String(4)),
        sa.Column("ultimos4_deepseek", sa.String(4)),
        sa.Column("ultimos4_elevenlabs", sa.String(4)),
        sa.Column("ultimos4_fishaudio", sa.String(4)),
        sa.Column(
            "atualizado_em",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )

    op.create_table(
        "sessoes_estudo",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "usuario_id",
            sa.String(36),
            sa.ForeignKey("usuarios.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("data_agendada", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", status_sessao, nullable=False, server_default="pendente"),
        sa.Column("topico_contexto", sa.String(255)),
        sa.Column("recorrencia", sa.String(20)),
        sa.Column(
            "criado_em", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index("idx_sessoes_pendentes", "sessoes_estudo", ["status", "data_agendada"])

    op.create_table(
        "mensagens",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "sessao_id",
            sa.String(36),
            sa.ForeignKey("sessoes_estudo.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("remetente", remetente, nullable=False),
        sa.Column("tipo_conteudo", tipo_conteudo, nullable=False),
        sa.Column("conteudo_texto", sa.Text),
        sa.Column("url_audio", sa.String(500)),
        sa.Column("whatsapp_message_id", sa.String(100), unique=True),
        sa.Column(
            "enviada_em", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index("idx_mensagens_sessao", "mensagens", ["sessao_id", "enviada_em"])

    op.create_table(
        "materiais_contexto",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "usuario_id",
            sa.String(36),
            sa.ForeignKey("usuarios.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("url_origem", sa.String(500), nullable=False),
        sa.Column("titulo", sa.String(300)),
        sa.Column("chunk_indice", sa.Integer, nullable=False, server_default="0"),
        sa.Column("conteudo_extraido", sa.Text, nullable=False),
        sa.Column("status", status_material, nullable=False, server_default="processando"),
        sa.Column("vetor_embedding", Vector(1536)),
        sa.Column(
            "criado_em", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("usuario_id", "url_origem", "chunk_indice", name="uq_material_chunk"),
    )
    op.execute(
        "CREATE INDEX idx_materiais_embedding ON materiais_contexto "
        "USING hnsw (vetor_embedding vector_cosine_ops)"
    )


def downgrade() -> None:
    op.drop_table("materiais_contexto")
    op.drop_table("mensagens")
    op.drop_table("sessoes_estudo")
    op.drop_table("configuracoes_api")
    op.drop_table("usuarios")
    for nome in ("status_material", "tipo_conteudo", "remetente", "status_sessao"):
        op.execute(f"DROP TYPE IF EXISTS {nome}")
