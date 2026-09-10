"""Chunking (SPEC-RF05 T05.3)."""

from __future__ import annotations

import pytest

from app.rag import dividir_em_chunks


def test_texto_vazio() -> None:
    assert dividir_em_chunks("") == []


def test_texto_so_com_espacos() -> None:
    assert dividir_em_chunks("   \n\t  ") == []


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


def test_texto_de_5000_tokens_com_os_defaults() -> None:
    """Cenário T05.3: chunks de ~800 tokens com sobreposição de 100."""
    palavras = [f"w{i}" for i in range(5000)]
    chunks = dividir_em_chunks(" ".join(palavras))

    # passo = 800 - 100 = 700 → começos em 0, 700, ..., 4200 (o último já cobre o fim).
    assert len(chunks) == 7
    assert all(len(chunk.split()) == 800 for chunk in chunks)
    assert chunks[-1].split()[-1] == "w4999"  # nada de texto perdido no fim
    assert chunks[0].split()[-100:] == chunks[1].split()[:100]  # overlap de 100


def test_nenhum_chunk_vazio_e_nada_se_perde() -> None:
    """Todo chunk tem conteúdo e a sequência cobre o texto inteiro, em ordem."""
    palavras = [f"w{i}" for i in range(1234)]
    chunks = dividir_em_chunks(" ".join(palavras), chunk_tokens=100, overlap=10)

    assert all(chunk.strip() for chunk in chunks)
    # Descontando a sobreposição de cada chunk, o texto original volta inteiro.
    reconstruido = chunks[0].split()
    for chunk in chunks[1:]:
        reconstruido.extend(chunk.split()[10:])
    assert reconstruido == palavras


def test_sem_sobreposicao() -> None:
    palavras = [f"w{i}" for i in range(20)]
    chunks = dividir_em_chunks(" ".join(palavras), chunk_tokens=5, overlap=0)

    assert len(chunks) == 4
    assert " ".join(chunks).split() == palavras  # sem repetição entre chunks


def test_espacos_multiplos_sao_normalizados() -> None:
    assert dividir_em_chunks("a \n\n b \t c", chunk_tokens=5, overlap=1) == ["a b c"]
