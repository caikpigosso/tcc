"""Assinatura do webhook (SPEC-RF01 T01.1)."""

from __future__ import annotations

import hashlib
import hmac

from app.whatsapp import assinatura_valida


def test_assinatura_valida() -> None:
    corpo = b'{"x":1}'
    sig = "sha256=" + hmac.new(b"segredo", corpo, hashlib.sha256).hexdigest()
    assert assinatura_valida("segredo", corpo, sig)


def test_assinatura_invalida() -> None:
    assert not assinatura_valida("segredo", b"{}", "sha256=deadbeef")
    assert not assinatura_valida("segredo", b"{}", None)
    assert not assinatura_valida("segredo", b"{}", "md5=abc")
