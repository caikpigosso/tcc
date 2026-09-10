"""Base declarativa compartilhada por todos os modelos."""

from __future__ import annotations

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Classe base dos modelos SQLAlchemy."""
