import json

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.nodes.responder import _montar_mensagens
from app.agents.runner import _carregar_historico
from app.agents.state import Turno, estado_inicial
from app.db import Mensagem, Remetente, SessaoEstudo, StatusSessao, TipoConteudo, Usuario
from tests import test_runner
from tests.conftest import AGENTE_TESTE
from tests.test_runner import AGORA
from tests.test_runtime_bilingue import configuracao

fabrica_sessao = test_runner.fabrica_sessao
session = test_runner.session
settings = test_runner.settings
usuario = test_runner.usuario


@pytest.mark.parametrize(
    ("idioma", "papel"), [("en", "alvo"), ("en-US", "alvo"), ("pt-BR", "materno")]
)
async def test_historico_confirmado_chega_ao_tutor_com_envelope_e_idioma(
    session: AsyncSession, usuario: Usuario, idioma: str, papel: str
) -> None:
    sessao = SessaoEstudo(
        agente_id=AGENTE_TESTE,
        id="historico-json",
        usuario_id=usuario.id,
        data_agendada=AGORA,
        status=StatusSessao.EM_ANDAMENTO,
    )
    session.add(sessao)
    await session.flush()
    session.add(
        Mensagem(
            sessao_id=sessao.id,
            remetente=Remetente.AGENTE,
            tipo_conteudo=TipoConteudo.AUDIO,
            idioma=idioma,
            conteudo_texto='How many "swords" does Asta have?',
            whatsapp_message_id="confirmado",
            enviada_em=AGORA,
        )
    )
    await session.flush()
    historico = await _carregar_historico(session, sessao.id)
    estado = estado_inicial(
        usuario_id=usuario.id,
        sessao_id=sessao.id,
        idioma_alvo="en",
        idioma_materno="pt-BR",
        historico=historico,
        configuracao_voz=configuracao(),
        mensagem_texto="Pode repetir?",
    )

    mensagens = _montar_mensagens(estado)

    anterior = next(m for m in mensagens if m.papel == "assistant")
    assert json.loads(anterior.conteudo) == {
        "segmentos": [{"idioma": papel, "texto": 'How many "swords" does Asta have?'}]
    }
    assert json.loads(mensagens[-1].conteudo)["mensagem_aluno"] == "Pode repetir?"
    assert historico[0].texto == 'How many "swords" does Asta have?'


@pytest.mark.parametrize("ativo", [False, True])
@pytest.mark.parametrize("idioma", [None, "es"])
def test_historico_sem_metadados_preserva_texto_sem_inventar_idioma(
    ativo: bool, idioma: str | None
) -> None:
    estado = estado_inicial(
        usuario_id="u",
        sessao_id="s",
        idioma_alvo="en",
        idioma_materno="pt-BR",
        historico=[Turno("aluno", "Hi"), Turno("agente", "Old reply", idioma=idioma)],
        configuracao_voz=configuracao() if ativo else None,
        mensagem_texto="continue",
    )

    mensagens = _montar_mensagens(estado)

    assert mensagens[1].conteudo == "Hi"
    anterior = mensagens[2]
    if ativo:
        assert anterior.papel == "user"
        assert json.loads(anterior.conteudo) == {
            "resposta_anterior_do_tutor": {"idioma": idioma, "texto": "Old reply"}
        }
    else:
        assert anterior.papel == "assistant"
        assert anterior.conteudo == "Old reply"
