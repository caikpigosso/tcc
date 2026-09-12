"""Nós detectar_erro / gerar_correcao (SPEC-RF02)."""

from __future__ import annotations

from app.agents.nodes.correction import (
    detectar_erro,
    deve_analisar,
    formatar_correcao,
    gerar_correcao,
)
from app.agents.state import Correcao
from tests.conftest import LLMStub, config


def test_deve_analisar_guardas() -> None:
    assert not deve_analisar("ok")
    assert not deve_analisar("👍")
    assert not deve_analisar("   ")
    assert not deve_analisar("I has")
    assert deve_analisar("I has eat lunch")


async def test_mensagem_curta_nao_chama_llm(estado) -> None:
    llm = LLMStub()
    out = await detectar_erro(estado(mensagem_texto="ok"), config(llm=llm))
    assert out == {"tem_erro": False, "correcoes": []}
    assert llm.chamadas == []


async def test_erro_detectado(estado) -> None:
    llm = LLMStub(
        [
            {
                "tem_erro": True,
                "trecho_original": "I has eat lunch",
                "trecho_corrigido": "I have eaten lunch",
                "explicacao": "Present perfect usa 'have' + particípio.",
                "categoria": "gramatica",
            }
        ]
    )
    out = await detectar_erro(estado(mensagem_texto="I has eat lunch"), config(llm=llm))
    assert out["tem_erro"] is True
    assert out["correcoes"][0].trecho_corrigido == "I have eaten lunch"
    assert llm.chamadas[0]["perfil"] == "forte"
    assert llm.chamadas[0]["json_mode"] is True


async def test_sem_erro(estado) -> None:
    llm = LLMStub([{"tem_erro": False}])
    out = await detectar_erro(estado(mensagem_texto="I like to travel"), config(llm=llm))
    assert out["tem_erro"] is False


async def test_categoria_invalida_vira_gramatica(estado) -> None:
    llm = LLMStub(
        [
            {
                "tem_erro": True,
                "trecho_original": "a b c d",
                "trecho_corrigido": "x",
                "categoria": "??",
            }
        ]
    )
    out = await detectar_erro(estado(mensagem_texto="a b c d"), config(llm=llm))
    assert out["correcoes"][0].categoria == "gramatica"


async def test_modo_proativo_nao_analisa(estado) -> None:
    llm = LLMStub()
    out = await detectar_erro(estado(modo="proativo", mensagem_texto="a b c d"), config(llm=llm))
    assert out["tem_erro"] is False and llm.chamadas == []


async def test_gerar_correcao_sem_erro(estado) -> None:
    out = await gerar_correcao(estado())
    assert out == {"correcao_texto": None}


# ---------------------------------------- vários erros no mesmo turno


AUDIO_REAL = (
    "Hi, my name is Kaike. I am a student, developer, software developer. "
    "My English learning is basic. My English talking, talking English is basic. "
    "My words is basic, and listening is basic."
)


async def test_audio_longo_recebe_os_erros_do_turno(estado) -> None:
    """SPEC-RF02 T02.13: um áudio com vários erros não sai corrigido pela metade."""
    llm = LLMStub(
        [
            {
                "tem_erro": True,
                "erros": [
                    {
                        "trecho_original": "My English talking, talking English is basic",
                        "trecho_corrigido": "My spoken English is basic",
                        "explicacao": "Em inglês não se repete o verbo assim.",
                        "categoria": "nao_nativo",
                    },
                    {
                        "trecho_original": "My words is basic",
                        "trecho_corrigido": "My vocabulary is basic",
                        "explicacao": "'words' é plural, então o verbo é 'are'.",
                        "categoria": "gramatica",
                    },
                ],
            }
        ]
    )

    out = await detectar_erro(estado(mensagem_texto=AUDIO_REAL), config(llm=llm))

    assert out["tem_erro"] is True
    assert [c.trecho_corrigido for c in out["correcoes"]] == [
        "My spoken English is basic",
        "My vocabulary is basic",
    ]


async def test_bloco_unico_reune_as_correcoes(estado) -> None:
    """Continua sendo um bloco por turno (SPEC-RF02 §5), com um título só."""
    st = estado()
    st["tem_erro"] = True
    st["correcoes"] = [
        Correcao("My words is basic", "My vocabulary is basic", "Plural.", "gramatica"),
        Correcao("My English talking", "My spoken English", "Mais natural.", "nao_nativo"),
    ]

    texto = (await gerar_correcao(st))["correcao_texto"]

    assert texto.count("✏️ Correção") == 1
    assert '"My vocabulary is basic"' in texto and '"My spoken English"' in texto
    assert "Plural." in texto and "Mais natural." in texto
    # Um erro por parágrafo, para o aluno distinguir os reparos.
    assert texto.split("\n\n")[0].startswith("✏️ Correção\nVocê disse:")


async def test_um_erro_mantem_o_formato_de_sempre() -> None:
    texto = formatar_correcao([Correcao("I has", "I have", "Concordância.", "gramatica")])

    assert texto == ('✏️ Correção\nVocê disse: "I has"\nMais natural: "I have"\nConcordância.')


async def test_limite_de_correcoes_por_turno(estado) -> None:
    """Corrigir tudo de uma vez afogaria um aluno iniciante."""
    frase = "one two three four five six"
    llm = LLMStub(
        [
            {
                "tem_erro": True,
                "erros": [
                    {
                        "trecho_original": palavra,
                        "trecho_corrigido": palavra.upper(),
                        "explicacao": "x",
                        "categoria": "gramatica",
                    }
                    for palavra in frase.split()
                ],
            }
        ]
    )

    out = await detectar_erro(estado(mensagem_texto=frase), config(llm=llm))

    assert len(out["correcoes"]) == 3


async def test_item_invalido_nao_derruba_os_demais(estado) -> None:
    """Antes, um trecho inventado descartava a correção inteira."""
    llm = LLMStub(
        [
            {
                "tem_erro": True,
                "erros": [
                    {
                        "trecho_original": "I never said this",
                        "trecho_corrigido": "nope",
                        "explicacao": "x",
                        "categoria": "gramatica",
                    },
                    {
                        "trecho_original": "My words is basic",
                        "trecho_corrigido": "My vocabulary is basic",
                        "explicacao": "Plural.",
                        "categoria": "gramatica",
                    },
                ],
            }
        ]
    )

    out = await detectar_erro(estado(mensagem_texto=AUDIO_REAL), config(llm=llm))

    assert out["tem_erro"] is True
    assert [c.trecho_original for c in out["correcoes"]] == ["My words is basic"]


async def test_trechos_sobrepostos_viram_um(estado) -> None:
    llm = LLMStub(
        [
            {
                "tem_erro": True,
                "erros": [
                    {
                        "trecho_original": "My words is basic",
                        "trecho_corrigido": "My vocabulary is basic",
                        "explicacao": "Plural.",
                        "categoria": "gramatica",
                    },
                    {
                        "trecho_original": "words is",
                        "trecho_corrigido": "words are",
                        "explicacao": "Plural.",
                        "categoria": "gramatica",
                    },
                ],
            }
        ]
    )

    out = await detectar_erro(estado(mensagem_texto=AUDIO_REAL), config(llm=llm))

    assert len(out["correcoes"]) == 1


async def test_lista_vazia_nao_vira_correcao(estado) -> None:
    llm = LLMStub([{"tem_erro": True, "erros": []}])

    out = await detectar_erro(estado(mensagem_texto=AUDIO_REAL), config(llm=llm))

    assert out == {"tem_erro": False, "correcoes": []}


async def test_forma_antiga_de_um_erro_ainda_e_aceita(estado) -> None:
    """Provedores ainda devolvem o JSON plano; não perder a correção por isso."""
    llm = LLMStub(
        [
            {
                "tem_erro": True,
                "trecho_original": "I has eat lunch",
                "trecho_corrigido": "I have eaten lunch",
                "explicacao": "Present perfect.",
                "categoria": "gramatica",
            }
        ]
    )

    out = await detectar_erro(estado(mensagem_texto="I has eat lunch"), config(llm=llm))

    assert [c.trecho_corrigido for c in out["correcoes"]] == ["I have eaten lunch"]
