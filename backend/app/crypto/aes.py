"""Cifra AES-256-GCM para tokens de API dos alunos (RNF01, ADR-003).

Formato armazenado: base64( nonce[12] || ciphertext || tag[16] ).
O ``usuario_id`` é usado como *associated data* (AAD): um ciphertext só
descriptografa para o mesmo usuário que o gerou.
"""

from __future__ import annotations

import base64
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_NONCE_BYTES = 12


class CryptoError(Exception):
    """Falha ao cifrar/decifrar (chave errada, dado adulterado, AAD diferente)."""


class TokenCipher:
    """Cifra/decifra segredos de um usuário com uma chave mestra de 32 bytes."""

    def __init__(self, master_key: bytes) -> None:
        if len(master_key) != 32:
            raise ValueError("A chave mestra deve ter 32 bytes (AES-256).")
        self._aead = AESGCM(master_key)

    def encrypt(self, plaintext: str, usuario_id: str) -> str:
        """Cifra ``plaintext`` amarrado a ``usuario_id``. Retorna base64."""
        if not plaintext:
            raise ValueError("Nada a cifrar.")
        nonce = os.urandom(_NONCE_BYTES)
        ct = self._aead.encrypt(nonce, plaintext.encode("utf-8"), usuario_id.encode("utf-8"))
        return base64.b64encode(nonce + ct).decode("ascii")

    def decrypt(self, token_b64: str, usuario_id: str) -> str:
        """Decifra o valor gerado por :meth:`encrypt` para o mesmo ``usuario_id``."""
        try:
            raw = base64.b64decode(token_b64, validate=True)
        except (ValueError, TypeError) as exc:
            raise CryptoError("Formato inválido.") from exc
        if len(raw) <= _NONCE_BYTES:
            raise CryptoError("Dado curto demais.")
        nonce, ct = raw[:_NONCE_BYTES], raw[_NONCE_BYTES:]
        try:
            pt = self._aead.decrypt(nonce, ct, usuario_id.encode("utf-8"))
        except InvalidTag as exc:
            raise CryptoError(
                "Falha de autenticação: dado adulterado ou usuário incorreto."
            ) from exc
        return pt.decode("utf-8")

    @staticmethod
    def ultimos4(plaintext: str) -> str:
        """Sufixo seguro para exibição no dashboard (nunca o valor inteiro)."""
        return plaintext[-4:] if len(plaintext) >= 4 else "*" * len(plaintext)


def new_master_key_b64() -> str:
    """Gera uma chave mestra aleatória (para popular ``AILANG_MASTER_KEY``)."""
    return base64.b64encode(AESGCM.generate_key(bit_length=256)).decode("ascii")
