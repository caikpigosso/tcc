"""SPEC-RF06 T06.4–T06.5 (RNF04)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.auth import (
    AuthError,
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)

SECRET = "segredo-de-teste"


def test_hash_e_verificacao() -> None:
    h = hash_password("senha-forte-123")
    assert h != "senha-forte-123"
    assert verify_password("senha-forte-123", h)
    assert not verify_password("outra", h)


def test_token_valido() -> None:
    tok = create_access_token("u-1", SECRET)
    assert decode_access_token(tok, SECRET) == "u-1"


def test_token_expirado() -> None:
    passado = datetime.now(timezone.utc) - timedelta(hours=2)
    tok = create_access_token("u-1", SECRET, expires_minutes=60, now=passado)
    with pytest.raises(AuthError, match="expirado"):
        decode_access_token(tok, SECRET)


def test_assinatura_errada() -> None:
    tok = create_access_token("u-1", SECRET)
    with pytest.raises(AuthError):
        decode_access_token(tok, "outro-segredo")


def test_token_lixo() -> None:
    with pytest.raises(AuthError):
        decode_access_token("abc.def.ghi", SECRET)
