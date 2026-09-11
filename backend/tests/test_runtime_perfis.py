import json

import httpx
import pytest

from app.agents.segments import resolver_segmentos, snapshot_configuracao
from app.voice.preferences import PerfilVoz
from app.voice.tts import ElevenLabsTTS, FishAudioTTS
from app.whatsapp import client
from tests.test_runner import ClienteFalso
from tests.test_runtime_bilingue import configuracao, estado_configurado


@pytest.mark.parametrize(
    "provedor,modelos",
    [
        ("fishaudio", ("s2-pro", "s2-pro")),
        ("fishaudio", ("s2-pro", "s2.1-pro")),
        ("fishaudio", ("s2.1-pro-free", "s2-pro")),
        ("fishaudio", ("s2-pro", "s2.1-pro-free")),
        ("elevenlabs", ("eleven_multilingual_v2", "eleven_multilingual_v2")),
        ("elevenlabs", ("eleven_multilingual_v2", "eleven_flash_v2_5")),
    ],
)
async def test_mesmo_provedor_mantem_modelos_e_vozes_independentes(monkeypatch, provedor, modelos):
    requisicoes = []

    def responder(request):
        requisicoes.append(request)
        return httpx.Response(200, content=b"OggS", headers={"content-type": "audio/ogg"})

    monkeypatch.setattr(
        client,
        "FishAudioTTS",
        lambda **kw: FishAudioTTS(**kw, transport=httpx.MockTransport(responder)),
    )
    monkeypatch.setattr(
        client,
        "ElevenLabsTTS",
        lambda **kw: ElevenLabsTTS(**kw, transport=httpx.MockTransport(responder)),
    )
    estado = estado_configurado()
    estado["configuracao_voz"] = configuracao().model_copy(
        update={
            "materno": PerfilVoz(
                provedor=provedor, modelo=modelos[0], voice_id="voz_materna", idioma="pt-BR"
            ),
            "alvo": PerfilVoz(
                provedor=provedor, modelo=modelos[1], voice_id="voz_alvo", idioma="en"
            ),
        }
    )
    respostas = resolver_segmentos(
        json.dumps(
            {
                "segmentos": [
                    {"idioma": "materno", "texto": "Olá!"},
                    {"idioma": "alvo", "texto": "Hello!"},
                ]
            }
        ),
        estado,
        "tutor",
        tipo="audio",
    )
    estado["configuracao_voz"] = configuracao()
    await client.enviar_respostas(
        ClienteFalso(), "qa", respostas, chaves_voz={provedor: "chave-ficticia"}
    )
    assert len(requisicoes) == 2
    if provedor == "fishaudio":
        assert [r.headers["model"] for r in requisicoes] == list(modelos)
        assert [json.loads(r.content)["reference_id"] for r in requisicoes] == [
            "voz_materna",
            "voz_alvo",
        ]
        assert all("language" not in json.loads(r.content) for r in requisicoes)
    else:
        assert [json.loads(r.content)["model_id"] for r in requisicoes] == list(modelos)
        assert [r.url.path.rsplit("/", 1)[-1] for r in requisicoes] == ["voz_materna", "voz_alvo"]
        assert "language_code" not in json.loads(requisicoes[0].content)


@pytest.mark.parametrize("motivo", ["chave", "idioma", "modelo"])
async def test_perfil_indisponivel_nao_usa_outro_provedor(monkeypatch, motivo):
    requisicoes = []

    def responder(request):
        requisicoes.append(request)
        return httpx.Response(200, content=b"OggS", headers={"content-type": "audio/ogg"})

    monkeypatch.setattr(
        client,
        "FishAudioTTS",
        lambda **kw: FishAudioTTS(**kw, transport=httpx.MockTransport(responder)),
    )
    estado = estado_configurado()
    if motivo != "chave":
        alteracao = {"idioma": "fr"} if motivo == "idioma" else {"modelo": "modelo_removido"}
        estado["configuracao_voz"] = configuracao().model_copy(
            update={"alvo": configuracao().alvo.model_copy(update=alteracao)}
        )
    respostas = resolver_segmentos(
        json.dumps(
            {
                "segmentos": [
                    {"idioma": "materno", "texto": "Olá!"},
                    {"idioma": "alvo", "texto": "Hello!"},
                ]
            }
        ),
        estado,
        "tutor",
        tipo="audio",
    )
    cliente = ClienteFalso()
    chaves = {"fishaudio": "chave-ficticia"}
    if motivo != "chave":
        chaves["elevenlabs"] = "chave-ficticia"
    await client.enviar_respostas(cliente, "qa", respostas, chaves_voz=chaves)
    assert len(requisicoes) == 1
    assert len(cliente.audios) == 1
    assert cliente.textos == [("qa", "Hello!")]


@pytest.mark.parametrize("bruto", ["{", '{"ativo":true}', '{"ativo":"false"}'])
def test_configuracao_corrompida_nao_reativa_voz_legada(bruto):
    assert snapshot_configuracao(bruto) == (None, True)
