"""SPEC-RF06 T06.1–T06.3 e ADR-003."""

from __future__ import annotations

import base64
import os

import pytest

from app.crypto import CryptoError, TokenCipher, new_master_key_b64


@pytest.fixture
def cipher() -> TokenCipher:
    return TokenCipher(os.urandom(32))


def test_round_trip(cipher: TokenCipher) -> None:
    ct = cipher.encrypt("sk-abc123", "u-1")
    assert cipher.decrypt(ct, "u-1") == "sk-abc123"


def test_nonce_unico_gera_ciphertexts_diferentes(cipher: TokenCipher) -> None:
    assert cipher.encrypt("mesmo", "u-1") != cipher.encrypt("mesmo", "u-1")


def test_adulteracao_falha(cipher: TokenCipher) -> None:
    ct = cipher.encrypt("segredo", "u-1")
    raw = bytearray(base64.b64decode(ct))
    raw[-1] ^= 0x01  # corrompe a tag
    with pytest.raises(CryptoError):
        cipher.decrypt(base64.b64encode(bytes(raw)).decode(), "u-1")


def test_usuario_diferente_falha(cipher: TokenCipher) -> None:
    ct = cipher.encrypt("segredo", "u-1")
    with pytest.raises(CryptoError):
        cipher.decrypt(ct, "u-2")


def test_chave_errada_falha() -> None:
    a, b = TokenCipher(os.urandom(32)), TokenCipher(os.urandom(32))
    ct = a.encrypt("segredo", "u-1")
    with pytest.raises(CryptoError):
        b.decrypt(ct, "u-1")


def test_tamanho_de_chave_invalido() -> None:
    with pytest.raises(ValueError):
        TokenCipher(b"curta")


def test_formato_invalido(cipher: TokenCipher) -> None:
    with pytest.raises(CryptoError):
        cipher.decrypt("nao-e-base64!!", "u-1")


def test_vazio_nao_cifra(cipher: TokenCipher) -> None:
    with pytest.raises(ValueError):
        cipher.encrypt("", "u-1")


def test_ultimos4() -> None:
    assert TokenCipher.ultimos4("sk-1234567890") == "7890"
    assert TokenCipher.ultimos4("ab") == "**"


def test_new_master_key_tem_32_bytes() -> None:
    assert len(base64.b64decode(new_master_key_b64())) == 32
