from app.agents.nodes.correction import detectar_erro
from app.agents.state import estado_inicial
from tests.conftest import LLMStub, config


async def test_correcao_de_frase_antes_de_ponto_sem_espaco_no_stt() -> None:
    estado = estado_inicial(
        usuario_id="u",
        sessao_id="s",
        idioma_alvo="en",
        idioma_materno="pt-BR",
        mensagem_era_audio=True,
        mensagem_texto="He have four swords.I like Asta.",
    )
    llm = LLMStub(
        [
            {
                "tem_erro": True,
                "trecho_original": "He have four swords.",
                "trecho_corrigido": "He has four swords.",
                "explicacao": "Use has com he.",
                "categoria": "gramatica",
            }
        ]
    )
    saida = await detectar_erro(estado, config(llm=llm))
    assert saida["tem_erro"] is True
    assert saida["correcoes"][0].trecho_corrigido == "He has four swords."
