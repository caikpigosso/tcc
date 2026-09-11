import pytest

from app.agents import construir_grafo, estado_inicial
from app.agents.nodes.fallback import transcrever_traduzir
from app.agents.nodes.intent import classificar_intencao
from app.agents.state import AgentState
from tests.conftest import LLMStub, config

PEDIDO_CONDICIONAL = (
    "Vamos continuar falando isso sobre os swords e vai falando comigo em inglês "
    "e aí depois a gente vai traduzindo se tiver alguma dificuldade."
)


def _estado(texto: str) -> AgentState:
    return estado_inicial(
        usuario_id="u",
        sessao_id="s",
        idioma_alvo="en",
        idioma_materno="pt-BR",
        mensagem_texto=texto,
        ultimo_audio_agente="Asta has four swords.",
    )


@pytest.mark.parametrize(
    "texto",
    [
        PEDIDO_CONDICIONAL,
        "Vamos continuar em inglês; se eu não entender, peço tradução",
        "Se eu não entender, traduz para mim.",
        "Traduz só se eu pedir.",
        "Pode traduzir depois.",
        "Não precisa traduzir agora.",
        "Não quero tradução, quero praticar.",
        "Don't translate, let's keep speaking English.",
        "If I don't understand, translate for me.",
        "Translate only if I ask.",
        "We can translate later.",
        "I learned to translate books.",
        "Translate is a verb.",
        "A tradução desse livro é boa.",
        "Se precisar, pode escrever.",
        "O personagem disse: translate, please.",
        "Eu não disse que não entendi.",
        'A frase "não entendi" está no livro.',
        'The character said: "translate, please".',
        "I didn't say that I don't understand.",
    ],
)
async def test_condicao_ou_assunto_nao_desvia_para_rf03(texto: str) -> None:
    # Given: há áudio anterior, mas não há pedido de ajuda atual.
    estado = _estado(texto)
    # When: a intenção é decidida pelo nó real.
    saida = await classificar_intencao(estado)
    # Then: o tutor continua a conversa, sem repetir o áudio anterior.
    assert saida["intencao"] == "conversar"


@pytest.mark.parametrize(
    "texto",
    [
        "traduz isso",
        "pode traduzir?",
        "quero a tradução",
        "tradução",
        "não entendi, traduz",
        "não entendi traduz pra mim",
        "não entendi e traduz pra mim",
        "I don't understand can you translate that",
        "se puder, traduz isso",
        "se puder traduz isso",
        "translate, please",
        "Could you translate that?",
        "Please translate if you can.",
        "I don't understand. Please translate.",
        "Se eu precisar, vou avisar. Agora traduz essa frase.",
        "Traduza agora e depois continuamos em inglês",
        "Translate now and later we can keep practicing",
        'Traduza "não entendi" para mim.',
    ],
)
async def test_pedido_atual_entrega_traducao(texto: str) -> None:
    # Given: pedido explícito atual e tradutor externo roteirizado.
    llm = LLMStub(["Asta tem quatro espadas."])
    # When: o nó RF03 prepara o conteúdo.
    saida = await transcrever_traduzir(_estado(texto), config(llm=llm))
    # Then: há tradução, não só transcrição e oferta.
    assert "Asta tem quatro espadas." in (saida["resposta_texto"] or "")


@pytest.mark.parametrize(
    "texto",
    [
        "não entendi, não traduz",
        "pode escrever?",
        "não escutei",
        "what?",
        "se puder, traduz",
        "If you can, translate that",
        "Can you repeat?",
    ],
)
async def test_ajuda_atual_mantem_rota_rf03(texto: str) -> None:
    estado = _estado(texto)
    saida = await classificar_intencao(estado)
    assert saida["intencao"] == "nao_entendi"


@pytest.mark.parametrize(
    "texto", ["não entendi, não traduz", "I don't understand; don't translate"]
)
async def test_dificuldade_atual_com_recusa_nao_traduz(texto: str) -> None:
    # Given: dificuldade atual, porém tradução explicitamente recusada.
    estado = _estado(texto)
    # When: o RF03 prepara a ajuda sem serviço externo.
    saida = await transcrever_traduzir(estado)
    # Then: mantém a etapa de transcrição, sem tentar tradução indisponível.
    assert "Asta has four swords." in (saida["resposta_texto"] or "")
    assert "indisponível" not in (saida["resposta_texto"] or "")


async def test_frase_real_continua_no_tutor_em_vez_de_repetir_audio() -> None:
    # Given: entrada real que desviava para tradução do último áudio.
    llm = LLMStub([{"tem_erro": False}, "Which sword is your favorite?"])
    # When: o grafo completo executa o turno.
    saida = await construir_grafo().ainvoke(_estado(PEDIDO_CONDICIONAL), config(llm=llm))
    # Then: responde ao assunto, sem entregar tradução/transcrição anterior.
    assert saida["intencao"] == "conversar"
    assert [resposta.texto for resposta in saida["respostas"]] == ["Which sword is your favorite?"]
