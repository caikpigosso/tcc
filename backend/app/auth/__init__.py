"""Autenticação do dashboard: bcrypt + JWT."""

from app.auth.security import (
    AuthError,
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)

__all__ = [
    "AuthError",
    "create_access_token",
    "decode_access_token",
    "hash_password",
    "verify_password",
]
