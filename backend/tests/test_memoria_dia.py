import json
from datetime import timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.memory import carregar_memoria_dia
from app.agents.nodes.responder import _montar_mensagens
from app.agents.runner import ServicosTurno, processar_turno
from app.config import Settings
from app.db import Mensagem, Remetente, SessaoEstudo, StatusSessao, TipoConteudo, Usuario
from tests import test_runner
from tests.conftest import AGENTE_TESTE
from tests.test_runner import AGORA, GrafoFalso, ProvedorFalso

fabrica_sessao = test_runner.fabrica_sessao
session = test_runner.session
settings = test_runner.settings
usuario = test_runner.usuario


async def test_tutor_recebe_memoria_de_outra_sessao_do_dia_sem_misturar_alunos(
    session: AsyncSession, usuario: Usuario, settings: Settings
) -> None:
    outro = Usuario(
        id="outro",
        nome="Outro",
        telefone_whatsapp="5500000000001",
        email="outro@example.test",
        senha_hash="hash",
    )
    session.add(outro)
    await session.flush()
    for sid, uid, horas in [
        ("anterior", usuario.id, 2),
        ("ontem", usuario.id, 24),
        ("privada", outro.id, 1),
    ]:
        session.add(
            SessaoEstudo(
                agente_id=AGENTE_TESTE,
                id=sid,
                usuario_id=uid,
                data_agendada=AGORA - timedelta(hours=horas),
                status=StatusSessao.CONCLUIDA,
            )
        )
    await session.flush()
    for sid, texto, horas, papel, tipo, wid in [
        (
            "anterior",
            "Eu gosto do Asta de Black Clover",
            2,
            Remetente.ALUNO,
            TipoConteudo.TEXTO,
            "entrada",
        ),
        (
            "anterior",
            "Falamos sobre as espadas dele",
            2,
            Remetente.AGENTE,
            TipoConteudo.AUDIO,
            "confirmado",
        ),
        ("anterior", "áudio sem confirmação", 2, Remetente.AGENTE, TipoConteudo.AUDIO, None),
        ("anterior", "correção antiga", 2, Remetente.AGENTE, TipoConteudo.CORRECAO, "correcao"),
        ("ontem", "assunto de ontem", 24, Remetente.ALUNO, TipoConteudo.TEXTO, "ontem"),
        ("privada", "conteúdo de outro aluno", 1, Remetente.ALUNO, TipoConteudo.TEXTO, "outro"),
    ]:
        session.add(
            Mensagem(
                sessao_id=sid,
                conteudo_texto=texto,
                remetente=papel,
                tipo_conteudo=tipo,
                whatsapp_message_id=wid,
                enviada_em=AGORA - timedelta(hours=horas),
            )
        )
    await session.commit()
    grafo = GrafoFalso()

    await processar_turno(
        session,
        usuario,
        texto="Do que falamos hoje ?",
        servicos=ServicosTurno(
            grafo=grafo,
            provedores={"openai": ProvedorFalso()},
            settings=settings,
            agora=lambda: AGORA,
        ),
    )

    estado = grafo.estados[0]
    assert estado["historico"] == []
    assert {t.texto for t in estado.get("memoria_dia", [])} == {
        "Eu gosto do Asta de Black Clover",
        "Falamos sobre as espadas dele",
    }
    pedidos = _montar_mensagens(estado)
    memoria = json.loads(pedidos[1].conteudo)
    assert {t["texto"] for t in memoria["historico_anterior_do_dia"]} == {
        "Eu gosto do Asta de Black Clover",
        "Falamos sobre as espadas dele",
    }
    assert json.loads(pedidos[-1].conteudo)["mensagem_aluno"] == "Do que falamos hoje ?"


async def test_memoria_corta_no_dia_local_exclui_futuro_e_sessao_atual(
    session: AsyncSession, usuario: Usuario
) -> None:
    atual = SessaoEstudo(
        agente_id=AGENTE_TESTE,
        id="atual",
        usuario_id=usuario.id,
        data_agendada=AGORA,
        status=StatusSessao.EM_ANDAMENTO,
    )
    anterior = SessaoEstudo(
        agente_id=AGENTE_TESTE,
        id="anterior",
        usuario_id=usuario.id,
        data_agendada=AGORA,
        status=StatusSessao.CONCLUIDA,
    )
    session.add_all([atual, anterior])
    await session.flush()
    for sid, texto, instante in [
        ("anterior", "antes da meia-noite local", AGORA.replace(hour=3, minute=59)),
        ("anterior", "hoje no fuso local", AGORA.replace(hour=4)),
        ("anterior", "mensagem futura", AGORA + timedelta(seconds=1)),
        ("atual", "contexto já presente", AGORA),
    ]:
        session.add(
            Mensagem(
                sessao_id=sid,
                remetente=Remetente.ALUNO,
                tipo_conteudo=TipoConteudo.TEXTO,
                conteudo_texto=texto,
                enviada_em=instante,
            )
        )
    await session.flush()

    memoria = await carregar_memoria_dia(session, usuario, atual, agora=AGORA)

    assert [t.texto for t in memoria] == ["hoje no fuso local"]


@pytest.mark.parametrize("tamanho", [10, 500])
async def test_memoria_tem_limites_de_mensagens_e_caracteres(
    session: AsyncSession, usuario: Usuario, tamanho: int
) -> None:
    atual = SessaoEstudo(
        agente_id=AGENTE_TESTE,
        id="atual",
        usuario_id=usuario.id,
        data_agendada=AGORA,
        status=StatusSessao.EM_ANDAMENTO,
    )
    anterior = SessaoEstudo(
        agente_id=AGENTE_TESTE,
        id="anterior",
        usuario_id=usuario.id,
        data_agendada=AGORA,
        status=StatusSessao.CONCLUIDA,
    )
    session.add_all([atual, anterior])
    await session.flush()
    for i in range(80):
        session.add(
            Mensagem(
                sessao_id=anterior.id,
                remetente=Remetente.ALUNO,
                tipo_conteudo=TipoConteudo.TEXTO,
                conteudo_texto=str(i).zfill(2) + "x" * (tamanho - 2),
                enviada_em=AGORA - timedelta(minutes=80 - i),
            )
        )
    await session.flush()

    memoria = await carregar_memoria_dia(session, usuario, atual, agora=AGORA)

    assert len(memoria) == (60 if tamanho == 10 else 24)
    assert sum(len(t.texto) for t in memoria) <= 12000
    assert memoria[-1].texto.startswith("79")
    assert [t.texto[:2] for t in memoria] == sorted(t.texto[:2] for t in memoria)
