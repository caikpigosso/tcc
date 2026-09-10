"""Nó formatar_saida (SPEC-RF01 T01.5, SPEC-RF02 T02.4)."""

from __future__ import annotations

from app.agents.nodes.output import formatar_saida


async def test_ordem_correcao_depois_audio(estado) -> None:
    st = estado()
    st.update(correcao_texto="✏️ Correção ...", resposta_texto="Nice!", resposta_em_audio=True)
    out = await formatar_saida(st)
    tipos = [r.tipo for r in out["respostas"]]
    assert tipos == ["correcao", "audio"]


async def test_so_texto(estado) -> None:
    st = estado()
    st.update(resposta_texto="Hello!")
    out = await formatar_saida(st)
    assert [r.tipo for r in out["respostas"]] == ["texto"]


async def test_fallback_quando_vazio(estado) -> None:
    out = await formatar_saida(estado())
    assert len(out["respostas"]) == 1 and out["respostas"][0].tipo == "texto"
