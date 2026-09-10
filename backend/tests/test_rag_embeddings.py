"""Chunking (SPEC-RF05 T05.3)."""

from __future__ import annotations

import pytest

from app.rag import dividir_em_chunks


def test_texto_vazio() -> None:
    assert dividir_em_chunks("") == []


def test_texto_curto_um_chunk() -> None:
    assert dividir_em_chunks("a b c", chunk_tokens=10, overlap=2) == ["a b c"]


def test_sobreposicao() -> None:
    palavras = [f"w{i}" for i in range(25)]
    chunks = dividir_em_chunks(" ".join(palavras), chunk_tokens=10, overlap=2)
    assert len(chunks) == 3
    assert chunks[0].split()[-2:] == chunks[1].split()[:2]  # overlap de 2


def test_overlap_invalido() -> None:
    with pytest.raises(ValueError):
        dividir_em_chunks("a b", chunk_tokens=2, overlap=2)
