"""Hash de senha (bcrypt) e tokens JWT do dashboard (RNF04)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import jwt
from passlib.context import CryptContext

_pwd = CryptContext(schemes=["bcrypt"], deprecated="auto")


class AuthError(Exception):
    """Token ausente, inválido ou expirado."""


def hash_password(senha: str) -> str:
    """Gera o hash bcrypt de uma senha em claro."""
    return str(_pwd.hash(senha))


def verify_password(senha: str, senha_hash: str) -> bool:
    """Compara senha em claro com o hash armazenado."""
    return bool(_pwd.verify(senha, senha_hash))


def create_access_token(
    usuario_id: str,
    secret: str,
    *,
    algorithm: str = "HS256",
    expires_minutes: int = 60,
    now: datetime | None = None,
) -> str:
    """Emite um JWT com ``sub=usuario_id`` e expiração."""
    issued = now or datetime.now(timezone.utc)
    payload: dict[str, Any] = {
        "sub": usuario_id,
        "iat": int(issued.timestamp()),
        "exp": int((issued + timedelta(minutes=expires_minutes)).timestamp()),
    }
    return jwt.encode(payload, secret, algorithm=algorithm)


def decode_access_token(token: str, secret: str, *, algorithm: str = "HS256") -> str:
    """Valida o JWT e devolve o ``usuario_id``. Lança :class:`AuthError` se inválido."""
    try:
        payload = jwt.decode(token, secret, algorithms=[algorithm])
    except jwt.ExpiredSignatureError as exc:
        raise AuthError("Token expirado.") from exc
    except jwt.InvalidTokenError as exc:
        raise AuthError("Token inválido.") from exc
    sub = payload.get("sub")
    if not isinstance(sub, str) or not sub:
        raise AuthError("Token sem sujeito.")
    return sub
