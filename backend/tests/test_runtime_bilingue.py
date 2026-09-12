import json

import httpx
import pytest

from app.agents.nodes.output import formatar_saida
from app.agents.nodes.responder import gerar_resposta
from app.agents.state import estado_inicial
from app.whatsapp.client import enviar_respostas
from tests.conftest import LLMStub, config
from tests.test_runner import ClienteFalso


def configuracao():
    from app.voice.preferences import ConfiguracaoVoz

    return ConfiguracaoVoz.model_validate(
        {
            "ativo": True,
            "materno": {
                "provedor": "fishaudio",
                "modelo": "s2-pro",
                "voice_id": "materna",
                "idioma": "pt-BR",
            },
            "alvo": {
                "provedor": "elevenlabs",
                "modelo": "eleven_multilingual_v2",
                "voice_id": "target",
                "idioma": "en",
            },
        }
    )


def estado_configurado(**campos):
    estado = estado_inicial(
        usuario_id="u",
        sessao_id="s",
        idioma_materno="pt-BR",
        idioma_alvo="en",
        preferencia_audio=True,
    )
    estado["configuracao_voz"] = configuracao()
    estado.update(campos)
    return estado


async def test_tutor_produz_segmentos_ordenados_do_mesmo_agente():
    estado = estado_configurado()
    llm = LLMStub(
        [
            {
                "segmentos": [
                    {"idioma": "materno", "texto": "Vamos praticar."},
                    {"idioma": "alvo", "texto": "Good morning!"},
                    {"idioma": "materno", "texto": "Agora tente você."},
                ]
            }
        ]
    )
    estado.update(await gerar_resposta(estado, config(llm=llm)))
    respostas = (await formatar_saida(estado, config(llm=llm)))["respostas"]
    assert [(r.texto, r.idioma, r.agente_origem, r.perfil_voz.provedor) for r in respostas] == [
        ("Vamos praticar.", "pt-BR", "tutor", "fishaudio"),
        ("Good morning!", "en", "tutor", "elevenlabs"),
        ("Agora tente você.", "pt-BR", "tutor", "fishaudio"),
    ]


@pytest.mark.parametrize(
    "saida",
    [
        "{invalid",
        json.dumps({"segmentos": []}),
        json.dumps({"segmentos": [{"idioma": "fr", "texto": "Bonjour"}]}),
        json.dumps({"segmentos": [{"idioma": "materno", "texto": "[laughing] Olá"}]}),
        json.dumps({"segmentos": [{"idioma": "alvo", "texto": "x" * 2001}]}),
        json.dumps({"segmentos": [{"idioma": "alvo", "texto": "Hi", "voice_id": "injetada"}]}),
    ],
)
async def test_envelope_invalido_degrada_em_texto_sem_expor_dados(saida):
    estado = estado_configurado()
    llm = LLMStub([saida])
    estado.update(await gerar_resposta(estado, config(llm=llm)))
    respostas = (await formatar_saida(estado, config(llm=llm)))["respostas"]
    assert len(respostas) == 1
    assert respostas[0].tipo == "texto"
    assert respostas[0].texto != saida
    assert not any(c in respostas[0].texto for c in "{}[]<>")


async def test_sintese_usa_perfil_exato_de_cada_segmento(monkeypatch):
    from app.voice.tts import ElevenLabsTTS, FishAudioTTS
    from app.whatsapp import client

    requests = []

    def responder(request):
        requests.append(request)
        return httpx.Response(200, content=b"OggS", headers={"content-type": "audio/ogg"})

    monkeypatch.setattr(
        client,
        "ElevenLabsTTS",
        lambda **kw: ElevenLabsTTS(**kw, transport=httpx.MockTransport(responder)),
    )
    monkeypatch.setattr(
        client,
        "FishAudioTTS",
        lambda **kw: FishAudioTTS(**kw, transport=httpx.MockTransport(responder)),
    )
    estado = estado_configurado()
    llm = LLMStub(
        [
            {
                "segmentos": [
                    {"idioma": "materno", "texto": "Olá!"},
                    {"idioma": "alvo", "texto": "Hello!"},
                ]
            }
        ]
    )
    estado.update(await gerar_resposta(estado, config(llm=llm)))
    respostas = (await formatar_saida(estado))["respostas"]
    cliente = ClienteFalso()
    await enviar_respostas(
        cliente, "123", respostas, chaves_voz={"fishaudio": "fish-key", "elevenlabs": "eleven-key"}
    )
    assert len(cliente.audios) == 2
    assert requests[0].headers["model"] == "s2-pro"
    assert json.loads(requests[0].content)["reference_id"] == "materna"
    assert requests[1].url.path.endswith("/target")
    assert json.loads(requests[1].content)["model_id"] == "eleven_multilingual_v2"


@pytest.mark.parametrize("modo", ["reativo", "proativo"])
async def test_politica_alvo_rejeita_segmento_materno(modo):
    from app.voice.preferences import PoliticasAgentes

    estado = estado_configurado(modo=modo)
    estado["configuracao_voz"] = configuracao().model_copy(
        update={"agentes": PoliticasAgentes(tutor="alvo")}
    )
    llm = LLMStub([{"segmentos": [{"idioma": "materno", "texto": "Olá!"}]}])
    estado.update(await gerar_resposta(estado, config(llm=llm)))
    respostas = (await formatar_saida(estado))["respostas"]
    assert [r.tipo for r in respostas] == ["texto"]
    assert respostas[0].texto != "Olá!"


async def test_apoio_aplica_politica_e_preserva_tipo_texto():
    from app.voice.preferences import PoliticasAgentes

    estado = estado_configurado(resposta_texto="Até logo!", intencao="encerrar")
    estado["configuracao_voz"] = configuracao().model_copy(
        update={"agentes": PoliticasAgentes(apoio="alvo")}
    )
    llm = LLMStub([{"segmentos": [{"idioma": "alvo", "texto": "See you soon!"}]}])
    respostas = (await formatar_saida(estado, config(llm=llm)))["respostas"]
    assert [(r.tipo, r.idioma, r.agente_origem, r.texto) for r in respostas] == [
        ("texto", "en", "apoio", "See you soon!")
    ]


async def test_correcao_continua_antes_dos_segmentos_sem_sintese():
    from app.agents.nodes.correction import gerar_correcao
    from app.agents.state import Correcao
    from app.voice.preferences import PoliticasAgentes

    estado = estado_configurado(
        tem_erro=True, correcoes=[Correcao("I has", "I have", "Use have with I.", "gramatica")]
    )
    estado["configuracao_voz"] = configuracao().model_copy(
        update={"agentes": PoliticasAgentes(correcao="alvo")}
    )
    estado.update(await gerar_correcao(estado))
    llm = LLMStub([{"segmentos": [{"idioma": "alvo", "texto": "How are you today?"}]}])
    estado.update(await gerar_resposta(estado, config(llm=llm)))
    respostas = (await formatar_saida(estado))["respostas"]
    assert [r.tipo for r in respostas] == ["correcao", "audio"]
    assert respostas[0].idioma == "en"
    assert respostas[0].agente_origem == "correcao"
    assert '"I has"' in respostas[0].texto and '"I have"' in respostas[0].texto


async def test_rf03_preserva_transcricao_e_confirma_oferta_no_idioma_da_politica():
    from app.agents.nodes.fallback import confirmou_traducao, transcrever_traduzir
    from app.agents.state import Turno
    from app.voice.preferences import PoliticasAgentes

    estado = estado_configurado(
        ultimo_audio_agente="Good morning!", mensagem_texto="não entendi", intencao="nao_entendi"
    )
    estado["configuracao_voz"] = configuracao().model_copy(
        update={"agentes": PoliticasAgentes(apoio="alvo")}
    )
    estado.update(await transcrever_traduzir(estado))
    respostas = (await formatar_saida(estado))["respostas"]
    assert respostas[0].texto == '"Good morning!"'
    assert respostas[-1].idioma == "en"
    estado["historico"] = [Turno("agente", respostas[-1].texto)]
    estado["mensagem_texto"] = "yes"
    assert confirmou_traducao(estado)


async def test_rf03_traduz_conteudo_citado_sem_reescrever_a_transcricao():
    from app.agents.nodes.fallback import transcrever_traduzir

    estado = estado_configurado(
        ultimo_audio_agente="Good morning!", mensagem_texto="traduz", intencao="nao_entendi"
    )
    llm = LLMStub(["Bom dia!"])
    estado.update(await transcrever_traduzir(estado, config(llm=llm)))
    respostas = (await formatar_saida(estado))["respostas"]
    assert [r.texto for r in respostas] == ['"Good morning!"', '"Bom dia!"']
    assert all(r.tipo == "texto" and r.agente_origem == "apoio" for r in respostas)
