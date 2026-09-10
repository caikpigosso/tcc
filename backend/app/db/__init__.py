"""Camada de persistência (SQLAlchemy async)."""

from app.db.base import Base
from app.db.models import (
    ConfiguracaoAPI,
    MaterialContexto,
    Mensagem,
    Remetente,
    SessaoEstudo,
    StatusMaterial,
    StatusSessao,
    TipoConteudo,
    Usuario,
)
from app.db.session import SessionLocal, engine, get_session

__all__ = [
    "Base",
    "ConfiguracaoAPI",
    "MaterialContexto",
    "Mensagem",
    "Remetente",
    "SessaoEstudo",
    "SessionLocal",
    "StatusMaterial",
    "StatusSessao",
    "TipoConteudo",
    "Usuario",
    "engine",
    "get_session",
]
