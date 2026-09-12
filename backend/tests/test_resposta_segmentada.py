"""Idioma e tamanho da resposta segmentada (SPEC-RF01 §12 e §17).

Dois problemas observados em conversa real, no mesmo turno: o aluno perguntou
inteiramente no idioma alvo e recebeu quase só materno de volta, partido em três
notas de voz seguidas.
"""

from __future__ import annotations

import pytest

from app.agents.language import tentativa_no_alvo
from app.agents.segments import instrucao_segmentos, resolver_segmentos
from tests.test_runtime_bilingue import estado_configurado

# ------------------------------------------------- tentativa no idioma alvo


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("Beleza, então vamos lá. What's your favorite character?", True),
        ("Okay, I like talk to instructor for Spanish, please.", True),
        ("Ok, vamos conversar por áudio. I am watching Black Clover now.", True),
        ("Tenho uma pequena base quase nada", False),
        ("Oi", False),
        ("", False),
        # Uma palavra solta não é uma tentativa de conversa no idioma alvo.
        ("Gostei do anime, muito nice", False),
    ],
)
def test_reconhece_tentativa_no_idioma_alvo(texto: str, esperado: bool) -> None:
    assert tentativa_no_alvo(texto, "pt-BR", "en") is esperado


def test_idiomas_iguais_nao_contam_como_tentativa() -> None:
    assert tentativa_no_alvo("Hello there my friend", "en", "en-US") is False


# ------------------------------------------------- o tutor acompanha o aluno


def test_instrucao_pede_alvo_quando_o_aluno_tentou_no_alvo() -> None:
    estado = estado_configurado(mensagem_texto="What's your favorite character?")

    instrucao = instrucao_segmentos(estado, "tutor")

    assert "predominantemente" in instrucao
    assert "alvo" in instrucao


def test_sem_tentativa_no_alvo_a_instrucao_nao_muda() -> None:
    estado = estado_configurado(mensagem_texto="Tenho uma pequena base quase nada")

    assert "predominantemente" not in instrucao_segmentos(estado, "tutor")


def test_politica_de_um_idioma_so_nao_recebe_o_direcionamento() -> None:
    """Com um papel único não há mistura a equilibrar."""
    from app.voice.preferences import PoliticasAgentes

    estado = estado_configurado(mensagem_texto="What's your favorite character?")
    estado["configuracao_voz"] = estado["configuracao_voz"].model_copy(
        update={"agentes": PoliticasAgentes(tutor="materno")}
    )

    assert "predominantemente" not in instrucao_segmentos(estado, "tutor")


def test_modo_proativo_nao_tem_mensagem_para_seguir() -> None:
    estado = estado_configurado(modo="proativo", mensagem_texto="")

    assert "predominantemente" not in instrucao_segmentos(estado, "tutor")


# ------------------------------------------------------- menos fragmentação


def test_instrucao_limita_os_blocos() -> None:
    instrucao = instrucao_segmentos(estado_configurado(), "tutor")

    assert "1 a 3 blocos" in instrucao
    assert "1 a 6 blocos" not in instrucao


def test_segmentos_seguidos_no_mesmo_idioma_viram_um_audio() -> None:
    """Duas frases em português não precisam de duas notas de voz."""
    estado = estado_configurado()
    bruto = (
        '{"segmentos":[{"idioma":"materno","texto":"Entendi, você quer um instrutor."},'
        '{"idioma":"materno","texto":"Mas por aqui eu sou seu tutor de inglês."}]}'
    )

    respostas = resolver_segmentos(bruto, estado, "tutor", tipo="audio")

    assert len(respostas) == 1
    assert respostas[0].texto == (
        "Entendi, você quer um instrutor. Mas por aqui eu sou seu tutor de inglês."
    )
    assert respostas[0].idioma == "pt-BR"


def test_troca_de_idioma_continua_separando_os_audios() -> None:
    """Cada idioma tem seu perfil de voz; juntar perderia a voz do outro."""
    estado = estado_configurado()
    bruto = (
        '{"segmentos":[{"idioma":"materno","texto":"Boa pergunta!"},'
        '{"idioma":"alvo","texto":"I like Yami."},'
        '{"idioma":"materno","texto":"E você?"}]}'
    )

    respostas = resolver_segmentos(bruto, estado, "tutor", tipo="audio")

    assert [r.idioma for r in respostas] == ["pt-BR", "en", "pt-BR"]


def test_juncao_respeita_o_limite_de_tamanho() -> None:
    """Um áudio gigante é pior que dois; acima do limite, não junta."""
    estado = estado_configurado()
    longo = "a" * 1200
    bruto = (
        '{"segmentos":[{"idioma":"materno","texto":"' + longo + '"},'
        '{"idioma":"materno","texto":"' + longo + '"}]}'
    )

    respostas = resolver_segmentos(bruto, estado, "tutor", tipo="audio")

    assert len(respostas) == 2
