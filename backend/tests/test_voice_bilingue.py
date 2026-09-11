from __future__ import annotations

import json
from collections.abc import AsyncIterator

import httpx
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.agents.runner import ChavesAluno, ServicosTurno
from app.agents.state import Resposta
from app.config import Settings
from app.crypto import TokenCipher
from app.db import Base, ConfiguracaoAPI, SessaoEstudo, StatusSessao, Usuario
from app.scheduler.jobs import DependenciasDisparo, _disparar_uma
from app.voice import ElevenLabsSTT, ElevenLabsTTS, FishAudioSTT
from app.whatsapp.client import enviar_respostas
from app.whatsapp.webhook import DependenciasWebhook, EventoMensagem, _atender, _transcrever
from tests.conftest import AGENTE_TESTE
from tests.test_runner import AGORA, ClienteFalso, GrafoFalso, ProvedorFalso

TEXTO_BILINGUE = "Vamos praticar sua apresentação: My name is Ana."


@pytest.mark.parametrize("provedor", [ElevenLabsSTT, FishAudioSTT])
async def test_audio_do_aluno_permite_detectar_idioma_materno(
    provedor: type[ElevenLabsSTT] | type[FishAudioSTT],
) -> None:
    # Given: o idioma falado pode diferir do idioma que o aluno estuda.
    pedidos: list[httpx.Request] = []

    def responder(pedido: httpx.Request) -> httpx.Response:
        pedidos.append(pedido)
        return httpx.Response(200, json={"text": "Como eu me apresento?"})

    stt = provedor(transport=httpx.MockTransport(responder))
    usuario = Usuario(idioma_alvo="en", idioma_materno="pt-BR")
    evento = EventoMensagem("telefone", "mensagem", "audio", media_id="midia")

    # When: o webhook transcreve a mensagem usando o adaptador real.
    aviso, texto = await _transcrever(
        ClienteFalso(), usuario, evento, stt, ChavesAluno(voz={stt.nome: "teste"})
    )

    # Then: o pedido permite detecção automática e preserva a transcrição.
    assert aviso is None
    assert texto == "Como eu me apresento?"
    assert b'name="language_code"' not in pedidos[0].content
    assert b'name="language"' not in pedidos[0].content


@pytest.mark.parametrize("idioma", [None, "pt-BR"])
async def test_entrega_detecta_idioma_mas_preserva_escolha_explicita(idioma: str | None) -> None:
    # Given: um modelo que aceita language_code e uma resposta bilíngue.
    pedidos: list[httpx.Request] = []

    def responder(pedido: httpx.Request) -> httpx.Response:
        pedidos.append(pedido)
        return httpx.Response(200, content=b"OggS-teste")

    tts = ElevenLabsTTS(modelo="eleven_turbo_v2_5", transport=httpx.MockTransport(responder))
    opcoes = {} if idioma is None else {"idioma": idioma}
    cliente = ClienteFalso()

    # When: a entrega usa o padrão ou uma escolha explícita do chamador.
    await enviar_respostas(
        cliente,
        "telefone",
        [Resposta(tipo="audio", texto=TEXTO_BILINGUE)],
        tts=tts,
        chaves_voz={"elevenlabs": "teste"},
        **opcoes,
    )

    # Then: só a escolha explícita fixa o idioma no provedor.
    corpo = json.loads(pedidos[0].content)
    assert corpo.get("language_code") == (None if idioma is None else "pt")
    assert corpo["text"] == TEXTO_BILINGUE
    assert len(cliente.audios) == 1


@pytest_asyncio.fixture
async def banco_voz() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conexao:
        await conexao.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest.mark.parametrize("proativo", [False, True])
async def test_webhook_e_scheduler_nao_forcam_idioma_do_audio_bilingue(
    banco_voz: async_sessionmaker[AsyncSession], proativo: bool
) -> None:
    # Given: aluno brasileiro estuda inglês e recebe orientação nos dois idiomas.
    settings = Settings(_env_file=None)
    pedidos: list[httpx.Request] = []

    def responder(pedido: httpx.Request) -> httpx.Response:
        pedidos.append(pedido)
        return httpx.Response(200, content=b"OggS-teste")

    tts = ElevenLabsTTS(modelo="eleven_turbo_v2_5", transport=httpx.MockTransport(responder))
    servicos = ServicosTurno(
        grafo=GrafoFalso({"respostas": [Resposta(tipo="audio", texto=TEXTO_BILINGUE)]}),
        provedores={"openai": ProvedorFalso()},
        settings=settings,
        agora=lambda: AGORA,
    )
    cliente = ClienteFalso()
    async with banco_voz() as session:
        usuario = Usuario(
            id="aluno",
            nome="Aluno",
            telefone_whatsapp="telefone",
            email="aluno@exemplo.test",
            senha_hash="hash",
            idioma_materno="pt-BR",
            idioma_alvo="en",
        )
        cipher = TokenCipher(settings.master_key)
        session.add_all(
            [
                usuario,
                ConfiguracaoAPI(
                    usuario_id=usuario.id,
                    token_openai_criptografado=cipher.encrypt("teste", usuario.id),
                    token_elevenlabs_criptografado=cipher.encrypt("teste", usuario.id),
                ),
            ]
        )
        await session.commit()

        # When: uma resposta é entregue pelo webhook ou pelo disparo agendado.
        if proativo:
            sessao = SessaoEstudo(
                agente_id=AGENTE_TESTE,
                usuario_id=usuario.id,
                data_agendada=AGORA,
                status=StatusSessao.EM_ANDAMENTO,
            )
            session.add(sessao)
            await session.commit()
            await _disparar_uma(
                session,
                sessao,
                AGORA,
                DependenciasDisparo(cliente=cliente, tts=tts, servicos=servicos),
            )
        else:
            await _atender(
                session,
                usuario,
                EventoMensagem("telefone", "mensagem", "texto", texto="Como me apresento?"),
                DependenciasWebhook(
                    abrir_sessao=banco_voz, cliente=cliente, tts=tts, servicos=servicos
                ),
            )

    # Then: o texto completo chega ao TTS sem o idioma-alvo forçado.
    corpo = json.loads(pedidos[0].content)
    assert "language_code" not in corpo
    assert corpo["text"] == TEXTO_BILINGUE
    assert len(cliente.audios) == 1
