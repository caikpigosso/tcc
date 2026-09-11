from collections.abc import Callable
from functools import partial

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.delivery import registrar_entrega
from app.agents.runner import (
    ServicosTurno,
    _carregar_historico,
    _ultimo_audio_agente,
    processar_turno,
)
from app.agents.state import Resposta
from app.db import Mensagem, Remetente, TipoConteudo, Usuario
from app.voice import FishAudioTTS
from app.whatsapp.client import WhatsAppError, enviar_respostas
from tests import test_runner
from tests.test_runner import AGORA, ClienteFalso, GrafoFalso
from tests.test_whatsapp_webhook import TTSFalso

fabrica_sessao = test_runner.fabrica_sessao
servicos = test_runner.servicos
session = test_runner.session
settings = test_runner.settings
usuario = test_runner.usuario


async def test_runner_nao_grava_resposta_antes_de_confirmar_envio(
    session: AsyncSession, usuario: Usuario, servicos: Callable[..., ServicosTurno]
) -> None:
    respostas = await processar_turno(
        session,
        usuario,
        texto="hello",
        servicos=servicos(GrafoFalso({"respostas": [Resposta("audio", "Hello!")]})),
    )
    assert respostas[0].tipo == "audio"
    assert (
        await session.scalar(select(Mensagem).where(Mensagem.remetente == Remetente.AGENTE)) is None
    )


@pytest.mark.parametrize("status", [200, 402, None])
async def test_tipo_persistido_corresponde_ao_envio_e_rf03(
    session: AsyncSession,
    usuario: Usuario,
    servicos: Callable[..., ServicosTurno],
    status: int | None,
) -> None:
    respostas = await processar_turno(
        session,
        usuario,
        texto="hello",
        servicos=servicos(GrafoFalso({"respostas": [Resposta("audio", "Hello!")]})),
    )
    requisicoes = []

    def responder(request: httpx.Request) -> httpx.Response:
        requisicoes.append(request)
        if status == 402:
            return httpx.Response(402, json={"message": "Insufficient API credit"})
        return httpx.Response(200, content=b"OggS-audio", headers={"content-type": "audio/ogg"})

    cliente = ClienteFalso()
    ids = await enviar_respostas(
        cliente,
        usuario.telefone_whatsapp,
        respostas,
        tts=FishAudioTTS(transport=httpx.MockTransport(responder)),
        chaves_voz={"fishaudio": "fake-key"} if status else {},
        on_sent=partial(registrar_entrega, session),
    )
    registro = await session.get(Mensagem, respostas[0].mensagem_id)
    assert registro is not None
    assert registro.whatsapp_message_id == ids[0]
    assert registro.sessao_id == respostas[0].sessao_id
    assert registro.tipo_conteudo == (TipoConteudo.AUDIO if status == 200 else TipoConteudo.TEXTO)
    assert len(cliente.audios) == (1 if status == 200 else 0)
    assert len(cliente.textos) == (0 if status == 200 else 1)
    assert len(requisicoes) == (1 if status else 0)
    assert await _ultimo_audio_agente(session, registro.sessao_id) == (
        "Hello!" if status == 200 else None
    )
    historico = await _carregar_historico(session, registro.sessao_id)
    assert historico[-1].era_audio is (status == 200)


@pytest.mark.parametrize("parcial", [False, True])
@pytest.mark.parametrize("sintetizar", [False, True])
async def test_falha_de_envio_nao_grava_item_mas_preserva_anterior(
    session: AsyncSession,
    usuario: Usuario,
    servicos: Callable[..., ServicosTurno],
    parcial: bool,
    sintetizar: bool,
) -> None:
    respostas = await processar_turno(
        session,
        usuario,
        texto="hello",
        servicos=servicos(
            GrafoFalso(
                {"respostas": [Resposta("correcao", "Correção"), Resposta("audio", "Hello!")]}
            )
        ),
    )

    class ClienteFalha(ClienteFalso):
        async def send_text(self, to: str, text: str) -> str:
            if not parcial or self.textos:
                raise WhatsAppError("Falha de transporte")
            return await super().send_text(to, text)

        async def send_audio(self, to: str, audio: bytes, mime: str) -> str:
            raise WhatsAppError("Falha de transporte")

    with pytest.raises(WhatsAppError):
        await enviar_respostas(
            ClienteFalha(),
            usuario.telefone_whatsapp,
            respostas,
            tts=TTSFalso(),
            chaves_voz={"elevenlabs": "fake-key"} if sintetizar else {},
            on_sent=partial(registrar_entrega, session),
        )
    await session.rollback()
    registros = list(
        (
            await session.scalars(select(Mensagem).where(Mensagem.remetente == Remetente.AGENTE))
        ).all()
    )
    assert len(registros) == int(parcial)
    if parcial:
        assert registros[0].id == respostas[0].mensagem_id
        assert registros[0].tipo_conteudo == TipoConteudo.CORRECAO
        assert registros[0].whatsapp_message_id == "wamid.texto1"


@pytest.mark.parametrize("identificador", ["", "   "])
async def test_id_vazio_nao_confirma_envio(
    session: AsyncSession,
    usuario: Usuario,
    servicos: Callable[..., ServicosTurno],
    identificador: str,
) -> None:
    respostas = await processar_turno(
        session,
        usuario,
        texto="hello",
        servicos=servicos(GrafoFalso({"respostas": [Resposta("texto", "Hello!")]})),
    )

    class ClienteSemId(ClienteFalso):
        async def send_text(self, to: str, text: str) -> str:
            return identificador

    with pytest.raises(WhatsAppError):
        await enviar_respostas(
            ClienteSemId(),
            usuario.telefone_whatsapp,
            respostas,
            on_sent=partial(registrar_entrega, session),
        )
    assert (
        await session.scalar(select(Mensagem).where(Mensagem.remetente == Remetente.AGENTE)) is None
    )


@pytest.mark.parametrize("identificador", [None, "", "   "])
async def test_audio_legado_sem_confirmacao_nao_alimenta_historico_ou_rf03(
    session: AsyncSession,
    usuario: Usuario,
    servicos: Callable[..., ServicosTurno],
    identificador: str | None,
) -> None:
    respostas = await processar_turno(
        session,
        usuario,
        texto="hello",
        servicos=servicos(GrafoFalso({"respostas": [Resposta("audio", "Hello!")]})),
    )
    sessao_id = respostas[0].sessao_id
    assert sessao_id is not None
    legado = Mensagem(
        sessao_id=sessao_id,
        remetente=Remetente.AGENTE,
        tipo_conteudo=TipoConteudo.AUDIO,
        conteudo_texto="Nunca confirmado",
        enviada_em=AGORA,
        whatsapp_message_id=identificador,
    )
    session.add(legado)
    await session.commit()
    assert await _ultimo_audio_agente(session, sessao_id) is None
    assert all(t.texto != "Nunca confirmado" for t in await _carregar_historico(session, sessao_id))
    assert legado.tipo_conteudo == TipoConteudo.AUDIO
    assert legado.whatsapp_message_id == identificador
