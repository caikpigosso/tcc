"""Identidades e limites duráveis de conversas por aluno e canal."""

import enum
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
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.models import _uuid, _valores

try:  # pgvector é opcional em ambientes de teste (SQLite)
    from pgvector.sqlalchemy import Vector
except ImportError:  # pragma: no cover
    Vector = None  # type: ignore[assignment,misc]


class TipoAgente(str, enum.Enum):
    ESTUDO = "estudo"
    ROTEADOR = "roteador"


class StatusConvite(str, enum.Enum):
    RESERVADO = "reservado"
    ENVIADO = "enviado"
    ACEITO = "aceito"
    RECUSADO = "recusado"
    EXPIRADO = "expirado"
    FALHOU = "falhou"


class StatusMemoria(str, enum.Enum):
    PENDENTE = "pendente"
    PRONTA = "pronta"
    ERRO = "erro"


class AgenteEstudo(Base):
    __tablename__ = "agentes_estudo"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    usuario_id: Mapped[str] = mapped_column(ForeignKey("usuarios.id", ondelete="CASCADE"))
    nome: Mapped[str] = mapped_column(String(150))
    identificador: Mapped[str] = mapped_column(String(64))
    idioma: Mapped[str] = mapped_column(String(10))
    tipo: Mapped[TipoAgente] = mapped_column(
        Enum(TipoAgente, native_enum=False, values_callable=_valores), default=TipoAgente.ESTUDO
    )
    ativo: Mapped[bool] = mapped_column(default=True)
    configuracao_voz_json: Mapped[str | None] = mapped_column(Text)
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        UniqueConstraint("usuario_id", "id", name="uq_agente_dono"),
        UniqueConstraint("usuario_id", "identificador", name="uq_agente_identificador"),
        Index("uq_agente_nome", "usuario_id", func.lower(nome), unique=True),
        Index(
            "uq_agente_roteador",
            "usuario_id",
            unique=True,
            postgresql_where=text("tipo = 'roteador'"),
            sqlite_where=text("tipo = 'roteador'"),
        ),
    )


class RoteamentoConversa(Base):
    __tablename__ = "roteamento_conversas"

    usuario_id: Mapped[str] = mapped_column(
        ForeignKey("usuarios.id", ondelete="CASCADE"), primary_key=True
    )
    canal: Mapped[str] = mapped_column(String(30), primary_key=True, default="whatsapp")
    agente_ativo_id: Mapped[str | None] = mapped_column(String(36))
    versao: Mapped[int] = mapped_column(default=0)
    atualizado_em: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    processamento_token: Mapped[str | None] = mapped_column(String(36))
    processamento_ate: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        ForeignKeyConstraint(
            ["usuario_id", "agente_ativo_id"],
            ["agentes_estudo.usuario_id", "agentes_estudo.id"],
            name="fk_rota_agente_dono",
        ),
    )


class ConviteEstudo(Base):
    __tablename__ = "convites_estudo"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    usuario_id: Mapped[str] = mapped_column(String(36))
    canal: Mapped[str] = mapped_column(String(30), default="whatsapp")
    agente_id: Mapped[str] = mapped_column(String(36))
    sessao_id: Mapped[str] = mapped_column(String(36), unique=True)
    status: Mapped[StatusConvite] = mapped_column(
        Enum(StatusConvite, native_enum=False, values_callable=_valores),
        default=StatusConvite.RESERVADO,
    )
    whatsapp_message_id: Mapped[str | None] = mapped_column(String(100), unique=True)
    confirmado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expira_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (
        ForeignKeyConstraint(
            ["usuario_id", "agente_id", "sessao_id"],
            ["sessoes_estudo.usuario_id", "sessoes_estudo.agente_id", "sessoes_estudo.id"],
            ondelete="CASCADE",
            name="fk_convite_sessao_escopo",
        ),
        Index(
            "uq_convite_pendente",
            "usuario_id",
            "canal",
            unique=True,
            postgresql_where=text("status IN ('reservado', 'enviado')"),
            sqlite_where=text("status IN ('reservado', 'enviado')"),
        ),
    )


class AgenteMaterial(Base):
    """Autorização por URL, preservada quando os chunks são reindexados."""

    __tablename__ = "agentes_materiais"
    usuario_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    agente_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    url_origem: Mapped[str] = mapped_column(String(500), primary_key=True)
    __table_args__ = (
        ForeignKeyConstraint(
            ["usuario_id", "agente_id"],
            ["agentes_estudo.usuario_id", "agentes_estudo.id"],
            ondelete="CASCADE",
            name="fk_material_agente_dono",
        ),
    )


class MemoriaSessao(Base):
    __tablename__ = "memorias_sessao"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    usuario_id: Mapped[str] = mapped_column(String(36))
    agente_id: Mapped[str] = mapped_column(String(36))
    sessao_id: Mapped[str] = mapped_column(String(36), unique=True)
    resumo: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[StatusMemoria] = mapped_column(
        Enum(StatusMemoria, native_enum=False, values_callable=_valores),
        default=StatusMemoria.PENDENTE,
    )
    tentativas: Mapped[int] = mapped_column(default=0)
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    atualizado_em: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    if Vector is not None:
        vetor_embedding: Mapped[list[float] | None] = mapped_column(Vector(1024))
    __table_args__ = (
        ForeignKeyConstraint(
            ["usuario_id", "agente_id", "sessao_id"],
            ["sessoes_estudo.usuario_id", "sessoes_estudo.agente_id", "sessoes_estudo.id"],
            ondelete="CASCADE",
            name="fk_memoria_sessao_escopo",
        ),
        Index("idx_memoria_agente", "usuario_id", "agente_id", "criado_em"),
    )
