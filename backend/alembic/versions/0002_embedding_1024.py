"""Embeddings locais: vetor_embedding passa de 1536 para 1024 dimensões (ADR-005).

Revision ID: 0002
Revises: 0001
Create Date: 2026-09-10

A dimensão segue o modelo ``Qwen/Qwen3-Embedding-0.6B``. Vetores existentes (se houver)
foram gerados por outro modelo e não são comparáveis: são zerados e os materiais voltam
a ``processando`` para reindexação.
"""

from __future__ import annotations

from alembic import op
from pgvector.sqlalchemy import Vector

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_materiais_embedding")
    op.execute("UPDATE materiais_contexto SET vetor_embedding = NULL, status = 'processando'")
    op.alter_column(
        "materiais_contexto",
        "vetor_embedding",
        type_=Vector(1024),
        existing_type=Vector(1536),
        postgresql_using="NULL",
    )
    op.execute(
        "CREATE INDEX idx_materiais_embedding ON materiais_contexto "
        "USING hnsw (vetor_embedding vector_cosine_ops)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_materiais_embedding")
    op.execute("UPDATE materiais_contexto SET vetor_embedding = NULL, status = 'processando'")
    op.alter_column(
        "materiais_contexto",
        "vetor_embedding",
        type_=Vector(1536),
        existing_type=Vector(1024),
        postgresql_using="NULL",
    )
    op.execute(
        "CREATE INDEX idx_materiais_embedding ON materiais_contexto "
        "USING hnsw (vetor_embedding vector_cosine_ops)"
    )
