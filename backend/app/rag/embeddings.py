"""Chunking de texto para embeddings (RF05)."""

from __future__ import annotations

_CHUNK_TOKENS = 800
_OVERLAP_TOKENS = 100


def dividir_em_chunks(
    texto: str, *, chunk_tokens: int = _CHUNK_TOKENS, overlap: int = _OVERLAP_TOKENS
) -> list[str]:
    """Divide por tokens aproximados (palavras) com sobreposição.

    Usa palavras como proxy de tokens para não depender de tokenizer nos testes;
    na Fase 5 pode-se trocar por ``tiktoken`` mantendo a assinatura.
    """
    palavras = texto.split()
    if not palavras:
        return []
    if chunk_tokens <= overlap:
        raise ValueError("chunk_tokens deve ser maior que overlap.")
    chunks: list[str] = []
    passo = chunk_tokens - overlap
    for inicio in range(0, len(palavras), passo):
        fim = inicio + chunk_tokens
        chunks.append(" ".join(palavras[inicio:fim]))
        if fim >= len(palavras):
            break
    return chunks
