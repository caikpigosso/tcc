import json
from copy import deepcopy
from functools import partial

import httpx
import pytest
from sqlalchemy import select

from app.agents.delivery import registrar_entrega
from app.agents.runner import ServicosTurno, processar_turno
from app.db import Mensagem, Remetente, SessaoEstudo, StatusSessao, Usuario
from app.scheduler.jobs import DependenciasDisparo, disparar_sessoes_pendentes
from app.voice import ElevenLabsTTS, FishAudioTTS
from app.voice.base import TTSProvider
from app.voice.preferences import PerfilVoz
from app.whatsapp import client as transporte
from tests.conftest import AGENTE_TESTE, LLMStub, RAGStub
from tests.test_runner import AGORA, ClienteFalso
from tests.voice_scenario import CONFIGURACAO, ELEVEN_VOZ, FISH_VOZ, USUARIO, cenario_voz


async def test_modelo_fish_gratuito_disponivel_para_salvar_e_recarregar() -> None:
    dados = deepcopy(CONFIGURACAO)
    dados["configuracao"]["materno"]["modelo"] = "s2.1-pro-free"
    async with cenario_voz() as cenario:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=cenario.app),
            base_url="http://teste",
            headers={"Authorization": f"Bearer {cenario.jwt}"},
        ) as api:
            salvo = await api.put("/api/v1/voz", json=dados)
            assert salvo.status_code == 200, salvo.text
            recarregado = await api.get("/api/v1/voz")
            assert recarregado.json()["configuracao"]["materno"]["modelo"] == "s2.1-pro-free"
            catalogo = await api.get("/api/v1/voz/catalogo")
            fish = next(p for p in catalogo.json()["provedores"] if p["id"] == "fishaudio")
            assert "s2.1-pro-free" in {m["id"] for m in fish["modelos"]}


@pytest.mark.parametrize("proativo", [False, True])
@pytest.mark.parametrize("falha_alvo", [False, True])
async def test_configuracao_salva_chega_ao_envio_e_historico(
    monkeypatch: pytest.MonkeyPatch,
    proativo: bool,
    falha_alvo: bool,
) -> None:
    requisicoes: list[httpx.Request] = []

    def sintetizar(request: httpx.Request) -> httpx.Response:
        requisicoes.append(request)
        if falha_alvo and request.url.host == "api.elevenlabs.io":
            return httpx.Response(402, json={"detail": "Sem saldo fictício"})
        return httpx.Response(200, content=b"OggS-teste", headers={"content-type": "audio/ogg"})

    def adaptador(perfil: PerfilVoz) -> TTSProvider:
        transport = httpx.MockTransport(sintetizar)
        if perfil.provedor == "fishaudio":
            return FishAudioTTS(
                modelo=perfil.modelo, voz_padrao=perfil.voice_id, transport=transport
            )
        return ElevenLabsTTS(modelo=perfil.modelo, voz_padrao=perfil.voice_id, transport=transport)

    monkeypatch.setattr(transporte, "tts_do_perfil", adaptador)
    async with cenario_voz() as cenario:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=cenario.app),
            base_url="http://teste",
            headers={"Authorization": f"Bearer {cenario.jwt}"},
        ) as api:
            salvo = await api.put("/api/v1/voz", json=CONFIGURACAO)
            assert salvo.status_code == 200, salvo.text
            recarregado = await api.get("/api/v1/voz")
            assert recarregado.json()["configuracao"] == CONFIGURACAO["configuracao"]

        llm = LLMStub(
            [
                {
                    "segmentos": [
                        {"idioma": "materno", "texto": "Vamos praticar uma saudação."},
                        {"idioma": "alvo", "texto": "Good morning!"},
                        {"idioma": "materno", "texto": "Agora tente você."},
                    ]
                }
            ]
        )
        llm.nome = "openai"
        servicos = ServicosTurno(
            provedores={"openai": llm},
            settings=cenario.settings,
            agora=lambda: AGORA,
            rag=RAGStub(),  # o grafo é o real; sem dublê o RAG iria ao banco da app
        )
        cliente = ClienteFalso()
        async with cenario.fabrica() as session:
            usuario = await session.get(Usuario, USUARIO)
            assert usuario is not None
            if proativo:
                session.add(
                    SessaoEstudo(
                        agente_id=AGENTE_TESTE,
                        usuario_id=USUARIO,
                        status=StatusSessao.PENDENTE,
                        data_agendada=AGORA,
                    )
                )
                await session.commit()
                deps = DependenciasDisparo(cliente=cliente, servicos=servicos, agora=lambda: AGORA)
                assert await disparar_sessoes_pendentes(session, deps=deps) == 1
                assert await disparar_sessoes_pendentes(session, deps=deps) == 0
            else:
                respostas = await processar_turno(session, usuario, texto="Olá", servicos=servicos)
                await transporte.enviar_respostas(
                    cliente,
                    usuario.telefone_whatsapp,
                    respostas,
                    chaves_voz={"fishaudio": "fish-ficticio", "elevenlabs": "eleven-ficticio"},
                    on_sent=partial(registrar_entrega, session),
                )
            registros = list(
                (
                    await session.scalars(
                        select(Mensagem).where(Mensagem.remetente == Remetente.AGENTE)
                    )
                ).all()
            )

        assert [r.url.host for r in requisicoes] == [
            "api.fish.audio",
            "api.elevenlabs.io",
            "api.fish.audio",
        ]
        assert [json.loads(r.content)["text"] for r in requisicoes] == [
            "Vamos praticar uma saudação.",
            "Good morning!",
            "Agora tente você.",
        ]
        assert requisicoes[0].headers["model"] == "s2-pro"
        assert json.loads(requisicoes[0].content)["reference_id"] == FISH_VOZ
        assert requisicoes[1].url.path == f"/v1/text-to-speech/{ELEVEN_VOZ}"
        assert json.loads(requisicoes[1].content)["model_id"] == "eleven_flash_v2_5"
        assert json.loads(requisicoes[1].content)["language_code"] == "en"
        assert len(registros) == 3
        assert {
            r.conteudo_texto: (r.idioma, r.agente_origem, r.tipo_conteudo.value) for r in registros
        } == {
            "Vamos praticar uma saudação.": ("pt-BR", "tutor", "audio"),
            "Good morning!": ("en", "tutor", "texto" if falha_alvo else "audio"),
            "Agora tente você.": ("pt-BR", "tutor", "audio"),
        }
        assert all(r.whatsapp_message_id for r in registros)
        assert len(cliente.audios) == (2 if falha_alvo else 3)
        assert len(cliente.textos) == (1 if falha_alvo else 0)
