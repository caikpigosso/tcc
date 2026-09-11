"""Modelos SQLAlchemy — espelho do diagrama de classes do projeto.

Tabelas: usuarios, configuracoes_api, sessoes_estudo, mensagens, materiais_contexto.
"""

from __future__ import annotations

import enum
import uuid
from datetime import datetime

from sqlalchemy import (
    DateTime,
    Enum,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

try:  # pgvector é opcional em ambientes de teste (SQLite)
    from pgvector.sqlalchemy import Vector
except ImportError:  # pragma: no cover
    Vector = None  # type: ignore[assignment,misc]


def _uuid() -> str:
    return str(uuid.uuid4())


def _valores(enum_cls: type[enum.Enum]) -> list[str]:
    """Faz o SQLAlchemy persistir o *valor* do membro, não seu nome.

    A migration cria os tipos do Postgres com os valores em minúsculas
    (``processado``); sem isto o ORM tentaria gravar ``PROCESSADO``.
    """
    return [str(m.value) for m in enum_cls]


class StatusSessao(str, enum.Enum):
    PENDENTE = "pendente"
    EM_ANDAMENTO = "em_andamento"
    CONCLUIDA = "concluida"
    CANCELADA = "cancelada"
    EXPIRADA = "expirada"


class Remetente(str, enum.Enum):
    ALUNO = "aluno"
    AGENTE = "agente"


class TipoConteudo(str, enum.Enum):
    TEXTO = "texto"
    AUDIO = "audio"
    CORRECAO = "correcao"


class StatusMaterial(str, enum.Enum):
    PROCESSANDO = "processando"
    PROCESSADO = "processado"
    ERRO = "erro"


class Usuario(Base):
    __tablename__ = "usuarios"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    nome: Mapped[str] = mapped_column(String(150), nullable=False)
    telefone_whatsapp: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    email: Mapped[str] = mapped_column(String(150), unique=True, nullable=False)
    senha_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    idioma_alvo: Mapped[str] = mapped_column(String(10), default="en", nullable=False)
    idioma_materno: Mapped[str] = mapped_column(String(10), default="pt-BR", nullable=False)
    fuso_horario: Mapped[str] = mapped_column(
        String(64), default="America/Campo_Grande", nullable=False
    )
    # Quando ligada, o tutor responde em áudio mesmo sem o aluno ter mandado áudio
    # (SPEC-RF01 §4) — é o que permite a sessão proativa do RF04 §7 sair em áudio.
    preferencia_audio: Mapped[bool] = mapped_column(default=False, nullable=False)
    configuracao_voz_json: Mapped[str | None] = mapped_column(Text)
    criado_em: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    configuracao: Mapped[ConfiguracaoAPI | None] = relationship(
        back_populates="usuario", uselist=False, cascade="all, delete-orphan"
    )
    sessoes: Mapped[list[SessaoEstudo]] = relationship(
        back_populates="usuario", cascade="all, delete-orphan"
    )
    materiais: Mapped[list[MaterialContexto]] = relationship(
        back_populates="usuario", cascade="all, delete-orphan"
    )


class ConfiguracaoAPI(Base):
    """Tokens de API do aluno, um por provedor, sempre cifrados (RNF01)."""

    __tablename__ = "configuracoes_api"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    usuario_id: Mapped[str] = mapped_column(
        ForeignKey("usuarios.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    # LLMs
    token_openai_criptografado: Mapped[str | None] = mapped_column(Text)
    token_anthropic_criptografado: Mapped[str | None] = mapped_column(Text)
    token_deepseek_criptografado: Mapped[str | None] = mapped_column(Text)
    token_kimi_criptografado: Mapped[str | None] = mapped_column(Text)
    token_glm_criptografado: Mapped[str | None] = mapped_column(Text)
    # Voz
    token_elevenlabs_criptografado: Mapped[str | None] = mapped_column(Text)
    token_fishaudio_criptografado: Mapped[str | None] = mapped_column(Text)
    # Sufixos para exibição (nunca o valor)
    ultimos4_openai: Mapped[str | None] = mapped_column(String(4))
    ultimos4_anthropic: Mapped[str | None] = mapped_column(String(4))
    ultimos4_deepseek: Mapped[str | None] = mapped_column(String(4))
    ultimos4_kimi: Mapped[str | None] = mapped_column(String(4))
    ultimos4_glm: Mapped[str | None] = mapped_column(String(4))
    ultimos4_elevenlabs: Mapped[str | None] = mapped_column(String(4))
    ultimos4_fishaudio: Mapped[str | None] = mapped_column(String(4))
    atualizado_em: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    usuario: Mapped[Usuario] = relationship(back_populates="configuracao")


class SessaoEstudo(Base):
    __tablename__ = "sessoes_estudo"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    agente_id: Mapped[str] = mapped_column(String(36), nullable=False)
    usuario_id: Mapped[str] = mapped_column(
        ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False
    )
    data_agendada: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[StatusSessao] = mapped_column(
        Enum(StatusSessao, name="status_sessao", values_callable=_valores),
        default=StatusSessao.PENDENTE,
        nullable=False,
    )
    topico_contexto: Mapped[str | None] = mapped_column(String(255))
    recorrencia: Mapped[str | None] = mapped_column(String(20))  # None | diaria | semanal
    criado_em: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    usuario: Mapped[Usuario] = relationship(back_populates="sessoes")
    mensagens: Mapped[list[Mensagem]] = relationship(
        back_populates="sessao", cascade="all, delete-orphan", order_by="Mensagem.enviada_em"
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["usuario_id", "agente_id"],
            ["agentes_estudo.usuario_id", "agentes_estudo.id"],
            name="fk_sessao_agente_dono",
        ),
        UniqueConstraint("usuario_id", "agente_id", "id", name="uq_sessao_escopo"),
        Index("idx_sessoes_agente", "usuario_id", "agente_id", "data_agendada"),
        # Usado pelos jobs do scheduler: varrem por status e data.
        Index("idx_sessoes_pendentes", "status", "data_agendada"),
        # Usado pelo dashboard e pelo runner, que filtram pelo aluno. O PostgreSQL
        # não indexa chave estrangeira sozinho, e o ON DELETE CASCADE também usa.
        Index("idx_sessoes_usuario", "usuario_id", "data_agendada"),
    )


class Mensagem(Base):
    __tablename__ = "mensagens"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    sessao_id: Mapped[str] = mapped_column(
        ForeignKey("sessoes_estudo.id", ondelete="CASCADE"), nullable=False
    )
    remetente: Mapped[Remetente] = mapped_column(
        Enum(Remetente, name="remetente", values_callable=_valores), nullable=False
    )
    tipo_conteudo: Mapped[TipoConteudo] = mapped_column(
        Enum(TipoConteudo, name="tipo_conteudo", values_callable=_valores), nullable=False
    )
    conteudo_texto: Mapped[str | None] = mapped_column(Text)
    idioma: Mapped[str | None] = mapped_column(String(10))
    agente_origem: Mapped[str | None] = mapped_column(String(20))
    categoria_correcao: Mapped[str | None] = mapped_column(String(20))
    url_audio: Mapped[str | None] = mapped_column(String(500))
    whatsapp_message_id: Mapped[str | None] = mapped_column(String(100), unique=True)
    enviada_em: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    sessao: Mapped[SessaoEstudo] = relationship(back_populates="mensagens")

    # Histórico da sessão e busca do último áudio do agente ordenam por estas colunas.
    __table_args__ = (Index("idx_mensagens_sessao", "sessao_id", "enviada_em"),)


class MaterialContexto(Base):
    """Um chunk de uma URL enviada pelo aluno, com seu embedding (RF05)."""

    __tablename__ = "materiais_contexto"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    usuario_id: Mapped[str] = mapped_column(
        ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False
    )
    url_origem: Mapped[str] = mapped_column(String(500), nullable=False)
    titulo: Mapped[str | None] = mapped_column(String(300))
    chunk_indice: Mapped[int] = mapped_column(default=0, nullable=False)
    conteudo_extraido: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[StatusMaterial] = mapped_column(
        Enum(StatusMaterial, name="status_material", values_callable=_valores),
        default=StatusMaterial.PROCESSANDO,
        nullable=False,
    )
    criado_em: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    if Vector is not None:
        # 1024 = dimensão do Qwen/Qwen3-Embedding-0.6B (ADR-005). Ao trocar de modelo,
        # alterar aqui, criar migration e reindexar os materiais.
        vetor_embedding: Mapped[list[float] | None] = mapped_column(Vector(1024))

    usuario: Mapped[Usuario] = relationship(back_populates="materiais")

    __table_args__ = (
        UniqueConstraint("usuario_id", "url_origem", "chunk_indice", name="uq_material_chunk"),
    )
