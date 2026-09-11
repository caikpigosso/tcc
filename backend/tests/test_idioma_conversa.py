import json

import pytest

from app.agents.nodes.responder import _montar_mensagens
from app.agents.segments import papeis_permitidos, resolver_segmentos
from app.agents.state import Turno
from app.voice.preferences import PoliticasAgentes
from tests.test_runtime_bilingue import estado_configurado


@pytest.mark.parametrize(
    "pedido",
    [
        "Vai falando comigo em inglês e depois traduzimos se precisar.",
        "Já começa me falando em inglês e eu vou responder.",
        "Vamos conversar em inglês sobre Black Clover.",
        "Please speak English with me.",
        "Can you speak English with me?",
        "Could you speak English?",
    ],
)
def test_pedido_de_imersao_restringe_apenas_tutor(pedido: str) -> None:
    estado = estado_configurado(mensagem_texto=pedido)
    assert papeis_permitidos(estado, "tutor") == ("alvo",)
    assert papeis_permitidos(estado, "correcao") == ("materno",)
    assert papeis_permitidos(estado, "apoio") == ("materno",)


def test_imersao_sobrevive_a_respostas_maternas_do_tutor() -> None:
    estado = estado_configurado(
        mensagem_texto="He have four swords.",
        historico=[Turno("aluno", "Fala comigo em inglês.")]
        + [Turno("agente", "Boa memória!", idioma="pt-BR")] * 13,
    )
    assert papeis_permitidos(estado, "tutor") == ("alvo",)
    respostas = resolver_segmentos(
        '{"segmentos":[{"idioma":"materno","texto":"Boa memória!"}]}',
        estado,
        "tutor",
        tipo="audio",
    )
    assert respostas[0].tipo == "texto"
    assert respostas[0].texto != "Boa memória!"


def test_pedido_mais_recente_muda_idioma_sem_alterar_configuracao() -> None:
    estado = estado_configurado(
        mensagem_texto="Agora converse comigo em português.",
        historico=[Turno("aluno", "Speak English with me.")],
    )
    assert papeis_permitidos(estado, "tutor") == ("materno",)
    assert estado["configuracao_voz"].agentes.tutor == "bilingue"


@pytest.mark.parametrize(
    "texto",
    [
        "Não fale em inglês agora.",
        "Don't speak English.",
        'O personagem disse "speak English".',
        "Como se fala em inglês?",
        "How do you say speak English in Portuguese?",
    ],
)
def test_mencao_ou_negacao_nao_ativa_imersao(texto: str) -> None:
    estado = estado_configurado(mensagem_texto=texto)
    assert papeis_permitidos(estado, "tutor") == ("materno", "alvo")


def test_explicacao_materna_suspende_imersao_somente_no_turno() -> None:
    historico = [Turno("aluno", "Fala em inglês comigo.")]
    estado = estado_configurado(
        mensagem_texto="Explique em português o que significa sword.", historico=historico
    )
    assert papeis_permitidos(estado, "tutor") == ("materno", "alvo")
    seguinte = estado_configurado(
        mensagem_texto="I like this sword.",
        historico=[*historico, Turno("aluno", estado["mensagem_texto"])],
    )
    assert papeis_permitidos(seguinte, "tutor") == ("alvo",)


def test_escolha_na_conversa_nao_ultrapassa_politica_do_painel() -> None:
    estado = estado_configurado(mensagem_texto="Speak English with me.")
    estado["configuracao_voz"] = estado["configuracao_voz"].model_copy(
        update={"agentes": PoliticasAgentes(tutor="materno")}
    )
    assert papeis_permitidos(estado, "tutor") == ("materno",)


def test_par_invertido_resolve_idioma_pelo_perfil_nao_por_nome_fixo() -> None:
    estado = estado_configurado(
        idioma_materno="en", idioma_alvo="pt-BR", mensagem_texto="Please speak Portuguese."
    )
    assert papeis_permitidos(estado, "tutor") == ("alvo",)


def test_imersao_preserva_fala_materna_como_dado_nao_exemplo_de_saida() -> None:
    estado = estado_configurado(
        mensagem_texto="Continue falando comigo em inglês.",
        historico=[Turno("agente", "Boa memória!", idioma="pt-BR")],
    )
    mensagens = _montar_mensagens(estado)
    assert mensagens[1].papel == "user"
    assert json.loads(mensagens[1].conteudo) == {
        "resposta_anterior_do_tutor": {"idioma": "pt-BR", "texto": "Boa memória!"}
    }


def test_cancelamento_do_idioma_nao_mantem_pedido_antigo() -> None:
    estado = estado_configurado(
        mensagem_texto="Não fale em inglês agora.",
        historico=[Turno("aluno", "Fala em inglês comigo.")],
    )
    assert papeis_permitidos(estado, "tutor") == ("materno", "alvo")


@pytest.mark.parametrize(
    "texto",
    [
        "Please explain in English.",
        "Meu amigo fala em português.",
        "Se eu precisar, fale em português.",
        "If I need help, speak Portuguese.",
    ],
)
def test_explicacao_no_alvo_ou_relato_preserva_imersao(texto: str) -> None:
    estado = estado_configurado(
        mensagem_texto=texto, historico=[Turno("aluno", "Fala em inglês comigo.")]
    )
    assert papeis_permitidos(estado, "tutor") == ("alvo",)


def test_negacao_em_outra_oracao_nao_cancela_pedido_de_idioma() -> None:
    estado = estado_configurado(mensagem_texto="Não sou iniciante, converse em inglês.")
    assert papeis_permitidos(estado, "tutor") == ("alvo",)
