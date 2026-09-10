"""Ajuste de índices conforme as consultas que o código realmente faz.

Revision ID: 0004
Revises: 0003
Create Date: 2026-09-10

Três mudanças:

1. **Cria `idx_sessoes_usuario`** em ``sessoes_estudo (usuario_id, data_agendada)``.
   O PostgreSQL **não** cria índice para uma chave estrangeira automaticamente — só
   a constraint. Essa era a única FK do esquema descoberta, e ela é usada por toda
   consulta do dashboard (``GET /sessoes``, o resumo em ``GET /dashboard/resumo``) e
   pelo runner ao procurar a sessão ativa do aluno, sempre ordenando por
   ``data_agendada``. Sem índice, cada uma dessas consultas varre a tabela inteira.
   O ``ON DELETE CASCADE`` também depende dele: apagar um aluno varria
   ``sessoes_estudo`` por completo para achar as linhas filhas.

2. **Remove `idx_telefone_whatsapp`.** A coluna já é ``UNIQUE``, e no PostgreSQL uma
   constraint de unicidade é implementada por um índice único — este segundo índice
   B-tree sobre a mesma coluna nunca é escolhido pelo planejador e só custa espaço e
   tempo de escrita a cada cadastro.

3. Nada muda em ``mensagens``: ``idx_mensagens_sessao`` já cobre
   ``(sessao_id, enviada_em)``, que é como o histórico e o ``ultimo_audio_agente``
   consultam. Ele existia aqui desde a 0001 sem estar declarado no modelo — isso foi
   corrigido em ``app/db/models.py`` para o esquema dos testes bater com o do banco.
"""

from __future__ import annotations

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index("idx_sessoes_usuario", "sessoes_estudo", ["usuario_id", "data_agendada"])
    op.drop_index("idx_telefone_whatsapp", table_name="usuarios")


def downgrade() -> None:
    op.create_index("idx_telefone_whatsapp", "usuarios", ["telefone_whatsapp"])
    op.drop_index("idx_sessoes_usuario", table_name="sessoes_estudo")
