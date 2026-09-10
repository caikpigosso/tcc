"""Roteador multi-LLM (RNF02)."""

from __future__ import annotations

import pytest

from app.llm import LLMError, LLMRouter, Mensagem, SemProvedorDisponivel
from tests.conftest import LLMStub


def _router(provedores: dict, chaves: dict, **kw: object) -> LLMRouter:
    return LLMRouter(
        provedores,
        chaves,
        preferencia_rapido=kw.get("rapido", ["deepseek", "openai", "anthropic"]),  # type: ignore[arg-type]
        preferencia_forte=kw.get("forte", ["anthropic", "openai", "deepseek"]),  # type: ignore[arg-type]
        embedding=kw.get("embedding"),  # type: ignore[arg-type]
    )


def test_candidatos_respeitam_preferencia_e_chaves() -> None:
    r = _router(
        {"openai": LLMStub(), "anthropic": LLMStub(), "deepseek": LLMStub()},
        {"openai": "k1", "anthropic": "k2"},  # deepseek sem chave
    )
    assert r.candidatos("forte") == ["anthropic", "openai"]
    assert r.candidatos("rapido") == ["openai", "anthropic"]


def test_provedor_com_chave_fora_da_preferencia_entra_no_fim() -> None:
    r = _router({"openai": LLMStub(), "extra": LLMStub()}, {"openai": "k", "extra": "k"})
    assert r.candidatos("forte") == ["openai", "extra"]


async def test_fallback_em_falha() -> None:
    falho = LLMStub(falhar=True)
    bom = LLMStub(["ok"])
    r = _router({"anthropic": falho, "openai": bom}, {"anthropic": "a", "openai": "b"})
    resp = await r.complete([Mensagem("user", "oi")], perfil="forte")
    assert resp.texto == "ok"
    assert len(falho.chamadas) == 1 and len(bom.chamadas) == 1


async def test_todos_falham_propaga_ultimo_erro() -> None:
    r = _router(
        {"anthropic": LLMStub(falhar=True), "openai": LLMStub(falhar=True)},
        {"anthropic": "a", "openai": "b"},
    )
    with pytest.raises(LLMError):
        await r.complete([Mensagem("user", "oi")])


async def test_sem_chave_nenhuma() -> None:
    r = _router({"openai": LLMStub()}, {})
    with pytest.raises(SemProvedorDisponivel):
        await r.complete([Mensagem("user", "oi")])


async def test_embed_sem_provedor() -> None:
    r = _router({"openai": LLMStub()}, {"openai": "k"})
    with pytest.raises(SemProvedorDisponivel):
        await r.embed(["texto"])
