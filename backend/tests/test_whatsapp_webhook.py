"""Webhook e cliente do WhatsApp (SPEC-RF01 T01.1, T01.4).

Assinatura HMAC, parsing do payload da Meta, roteamento até o runner e entrega
das respostas. Nenhum teste toca a rede: o cliente da Meta, o STT, o TTS e o
grafo são dublês.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest
import pytest_asyncio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.agents.runner import ChavesAluno, ServicosTurno
from app.agents.state import Resposta
from app.config import Settings
from app.crypto import TokenCipher
from app.db import Base, ConfiguracaoAPI, Mensagem, Remetente, Usuario
from app.whatsapp import (
    DependenciasWebhook,
    EventoMensagem,
    assinatura_valida,
    dependencias,
    enviar_respostas,
    extrair_mensagens,
    router,
    stt_do_aluno,
    tts_do_aluno,
    variantes_telefone,
)
from app.whatsapp.webhook import MSG_AUDIO_FALHOU, MSG_SEM_STT, MSG_TIPO_NAO_SUPORTADO
from tests.test_runner import AGORA, ClienteFalso, GrafoFalso, ProvedorFalso

TELEFONE = "5567999998888"


# --------------------------------------------------------------------------- dublês
class STTFalso:
    nome = "elevenlabs"

    def __init__(self, texto: str = "I ate lunch", erro: Exception | None = None) -> None:
        self._texto = texto
        self._erro = erro
        self.chamadas: list[tuple[bytes, str]] = []

    async def transcribe(self, audio: bytes, mime: str, *, language: str, api_key: str) -> str:
        self.chamadas.append((audio, mime))
        if self._erro is not None:
            raise self._erro
        return self._texto


class TTSFalso:
    nome = "elevenlabs"

    def __init__(self, erro: Exception | None = None) -> None:
        self._erro = erro
        self.textos: list[str] = []

    async def synthesize(
        self, text: str, *, language: str, api_key: str, voice_id: str | None = None
    ) -> tuple[bytes, str]:
        self.textos.append(text)
        if self._erro is not None:
            raise self._erro
        return b"binario-ogg", "audio/ogg; codecs=opus"


# ------------------------------------------------------------------------ fixtures
@pytest.fixture
def settings() -> Settings:
    return Settings(_env_file=None)


@pytest_asyncio.fixture
async def fabrica_sessao() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    await engine.dispose()


async def _criar_aluno(
    fabrica: async_sessionmaker[AsyncSession], settings: Settings, *, com_voz: bool
) -> Usuario:
    async with fabrica() as session:
        u = Usuario(
            id="u-1",
            nome="Aluno de Teste",
            telefone_whatsapp=f"+{TELEFONE}",  # cadastro com '+', a Meta manda sem
            email="aluno@exemplo.test",
            senha_hash="hash",
            idioma_alvo="en",
            idioma_materno="pt-BR",
        )
        session.add(u)
        await session.flush()
        cipher = TokenCipher(settings.master_key)
        session.add(
            ConfiguracaoAPI(
                usuario_id=u.id,
                token_openai_criptografado=cipher.encrypt("sk-token", u.id),
                token_elevenlabs_criptografado=(
                    cipher.encrypt("el-token", u.id) if com_voz else None
                ),
            )
        )
        await session.commit()
        return u


@pytest_asyncio.fixture
async def aluno(fabrica_sessao: async_sessionmaker[AsyncSession], settings: Settings) -> Usuario:
    return await _criar_aluno(fabrica_sessao, settings, com_voz=True)


@pytest_asyncio.fixture
async def aluno_sem_voz(
    fabrica_sessao: async_sessionmaker[AsyncSession], settings: Settings
) -> Usuario:
    """Aluno com LLM cadastrado mas sem nenhum provedor de voz."""
    return await _criar_aluno(fabrica_sessao, settings, com_voz=False)


@pytest.fixture
def montar_deps(
    fabrica_sessao: async_sessionmaker[AsyncSession], settings: Settings
) -> Callable[..., DependenciasWebhook]:
    def _fazer(
        grafo: Any | None = None,
        cliente: ClienteFalso | None = None,
        stt: Any | None = None,
        tts: Any | None = None,
    ) -> DependenciasWebhook:
        return DependenciasWebhook(
            abrir_sessao=fabrica_sessao,
            cliente=cliente or ClienteFalso(),
            stt=stt,
            tts=tts,
            servicos=ServicosTurno(
                grafo=grafo or GrafoFalso({"respostas": [Resposta(tipo="texto", texto="Hi!")]}),
                provedores={"openai": ProvedorFalso()},
                settings=settings,
                agora=lambda: AGORA,
            ),
        )

    return _fazer


@pytest.fixture
def cliente_http(settings: Settings) -> Callable[[DependenciasWebhook], TestClient]:
    def _fazer(deps: DependenciasWebhook) -> TestClient:
        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[dependencias] = lambda: deps
        return TestClient(app)

    return _fazer


def _assinar(corpo: bytes, settings: Settings) -> dict[str, str]:
    assinatura = hmac.new(settings.whatsapp_app_secret.encode(), corpo, hashlib.sha256).hexdigest()
    return {"X-Hub-Signature-256": f"sha256={assinatura}", "Content-Type": "application/json"}


def _envelope(*mensagens: dict[str, Any], extra: dict[str, Any] | None = None) -> bytes:
    valor: dict[str, Any] = {"messaging_product": "whatsapp"}
    if mensagens:
        valor["messages"] = list(mensagens)
    valor.update(extra or {})
    payload = {
        "object": "whatsapp_business_account",
        "entry": [{"id": "123", "changes": [{"field": "messages", "value": valor}]}],
    }
    return json.dumps(payload).encode()


def _msg_texto(texto: str = "hello there", wamid: str = "wamid.1") -> dict[str, Any]:
    return {"from": TELEFONE, "id": wamid, "type": "text", "text": {"body": texto}}


def _msg_audio(wamid: str = "wamid.2") -> dict[str, Any]:
    return {"from": TELEFONE, "id": wamid, "type": "audio", "audio": {"id": "media-99"}}


async def _contar_mensagens(fabrica: async_sessionmaker[AsyncSession], **filtros: Any) -> int:
    async with fabrica() as session:
        stmt = select(func.count()).select_from(Mensagem)
        for coluna, valor in filtros.items():
            stmt = stmt.where(getattr(Mensagem, coluna) == valor)
        return int(await session.scalar(stmt) or 0)


# --------------------------------------------------------------- assinatura (T01.1)
def test_assinatura_valida() -> None:
    corpo = b'{"x":1}'
    sig = "sha256=" + hmac.new(b"segredo", corpo, hashlib.sha256).hexdigest()
    assert assinatura_valida("segredo", corpo, sig)


def test_assinatura_invalida() -> None:
    assert not assinatura_valida("segredo", b"{}", "sha256=deadbeef")
    assert not assinatura_valida("segredo", b"{}", None)
    assert not assinatura_valida("segredo", b"{}", "md5=abc")


def test_post_com_assinatura_invalida_responde_403(
    montar_deps: Callable[..., DependenciasWebhook],
    cliente_http: Callable[[DependenciasWebhook], TestClient],
) -> None:
    deps = montar_deps()
    resp = cliente_http(deps).post(
        "/webhook/whatsapp",
        content=_envelope(_msg_texto()),
        headers={"X-Hub-Signature-256": "sha256=deadbeef"},
    )
    assert resp.status_code == 403
    assert deps.cliente is not None
    assert deps.cliente.textos == []  # type: ignore[union-attr]


# ------------------------------------------------------------------------- parsing
def test_extrair_mensagens_ignora_statuses() -> None:
    payload = json.loads(_envelope(extra={"statuses": [{"id": "wamid.x", "status": "read"}]}))
    assert extrair_mensagens(payload) == []


def test_extrair_mensagens_texto_e_audio() -> None:
    payload = json.loads(_envelope(_msg_texto("oi", "wamid.a"), _msg_audio("wamid.b")))
    eventos = extrair_mensagens(payload)
    assert eventos == [
        EventoMensagem(TELEFONE, "wamid.a", "texto", texto="oi"),
        EventoMensagem(TELEFONE, "wamid.b", "audio", media_id="media-99"),
    ]


def test_extrair_mensagens_tolera_payload_estranho() -> None:
    assert extrair_mensagens({}) == []
    assert extrair_mensagens({"entry": "isto não é lista"}) == []
    assert (
        extrair_mensagens({"entry": [{"changes": [{"value": {"messages": ["texto solto"]}}]}]})
        == []
    )


def test_extrair_mensagens_marca_tipo_nao_suportado() -> None:
    payload = json.loads(
        _envelope({"from": TELEFONE, "id": "wamid.c", "type": "image", "image": {"id": "i"}})
    )
    assert extrair_mensagens(payload)[0].tipo == "outro"


def test_variantes_de_telefone() -> None:
    assert set(variantes_telefone("5567999998888")) == {
        "5567999998888",
        "+5567999998888",
        "556799998888",  # mesmo número sem o nono dígito
        "+556799998888",
    }
    assert variantes_telefone("+55 (67) 99999-8888") == variantes_telefone("5567999998888")
    assert variantes_telefone("") == []


# ----------------------------------------------------------------------- fluxo POST
def test_evento_de_status_responde_200_sem_efeito(
    settings: Settings,
    montar_deps: Callable[..., DependenciasWebhook],
    cliente_http: Callable[[DependenciasWebhook], TestClient],
) -> None:
    deps = montar_deps()
    corpo = _envelope(extra={"statuses": [{"id": "wamid.x", "status": "delivered"}]})
    resp = cliente_http(deps).post(
        "/webhook/whatsapp", content=corpo, headers=_assinar(corpo, settings)
    )

    assert resp.status_code == 200
    assert resp.json() == {"status": "recebido", "eventos": "0"}
    assert deps.cliente is not None
    assert deps.cliente.textos == []  # type: ignore[union-attr]


def test_telefone_desconhecido_responde_200_e_ignora(
    settings: Settings,
    montar_deps: Callable[..., DependenciasWebhook],
    cliente_http: Callable[[DependenciasWebhook], TestClient],
) -> None:
    deps = montar_deps()
    corpo = _envelope(
        {"from": "5511000000000", "id": "wamid.z", "type": "text", "text": {"body": "oi"}}
    )
    resp = cliente_http(deps).post(
        "/webhook/whatsapp", content=corpo, headers=_assinar(corpo, settings)
    )

    assert resp.status_code == 200
    assert deps.cliente is not None
    assert deps.cliente.textos == []  # type: ignore[union-attr]


def test_mensagem_de_texto_ponta_a_ponta(
    aluno: Usuario,
    settings: Settings,
    fabrica_sessao: async_sessionmaker[AsyncSession],
    montar_deps: Callable[..., DependenciasWebhook],
    cliente_http: Callable[[DependenciasWebhook], TestClient],
) -> None:
    grafo = GrafoFalso(
        {
            "respostas": [
                Resposta(tipo="correcao", texto="Correção"),
                Resposta(tipo="texto", texto="Nice! And you?"),
            ]
        }
    )
    cliente = ClienteFalso()
    deps = montar_deps(grafo=grafo, cliente=cliente)
    corpo = _envelope(_msg_texto("I has eat lunch", "wamid.texto"))

    resp = cliente_http(deps).post(
        "/webhook/whatsapp", content=corpo, headers=_assinar(corpo, settings)
    )

    assert resp.status_code == 200
    assert len(grafo.estados) == 1
    assert grafo.estados[0]["mensagem_texto"] == "I has eat lunch"
    assert [texto for _, texto in cliente.textos] == ["Correção", "Nice! And you?"]
    assert all(destino == f"+{TELEFONE}" for destino, _ in cliente.textos)


def test_reenvio_do_mesmo_evento_nao_duplica(
    aluno: Usuario,
    settings: Settings,
    fabrica_sessao: async_sessionmaker[AsyncSession],
    montar_deps: Callable[..., DependenciasWebhook],
    cliente_http: Callable[[DependenciasWebhook], TestClient],
) -> None:
    grafo = GrafoFalso(
        {"respostas": [Resposta(tipo="texto", texto="Hi!")]},
        {"respostas": [Resposta(tipo="texto", texto="Hi de novo!")]},
    )
    cliente = ClienteFalso()
    deps = montar_deps(grafo=grafo, cliente=cliente)
    http = cliente_http(deps)
    corpo = _envelope(_msg_texto("hello", "wamid.repetido"))

    http.post("/webhook/whatsapp", content=corpo, headers=_assinar(corpo, settings))
    http.post("/webhook/whatsapp", content=corpo, headers=_assinar(corpo, settings))

    assert len(grafo.estados) == 1
    assert [texto for _, texto in cliente.textos] == ["Hi!"]


def test_audio_sem_provedor_de_voz_pede_texto(
    aluno_sem_voz: Usuario,
    settings: Settings,
    montar_deps: Callable[..., DependenciasWebhook],
    cliente_http: Callable[[DependenciasWebhook], TestClient],
) -> None:
    grafo = GrafoFalso({"respostas": [Resposta(tipo="texto", texto="nunca")]})
    cliente = ClienteFalso()
    deps = montar_deps(grafo=grafo, cliente=cliente, stt=None)
    corpo = _envelope(_msg_audio())

    cliente_http(deps).post("/webhook/whatsapp", content=corpo, headers=_assinar(corpo, settings))

    assert [texto for _, texto in cliente.textos] == [MSG_SEM_STT]
    assert grafo.estados == []  # RF01 §3: o grafo não roda sem transcrição
    assert cliente.baixados == []


def test_audio_com_stt_transcreve_e_invoca_grafo(
    aluno: Usuario,
    settings: Settings,
    montar_deps: Callable[..., DependenciasWebhook],
    cliente_http: Callable[[DependenciasWebhook], TestClient],
) -> None:
    grafo = GrafoFalso({"respostas": [Resposta(tipo="audio", texto="Sounds good!")]})
    cliente, stt, tts = ClienteFalso(), STTFalso("I ate lunch"), TTSFalso()
    deps = montar_deps(grafo=grafo, cliente=cliente, stt=stt, tts=tts)
    corpo = _envelope(_msg_audio("wamid.audio"))

    cliente_http(deps).post("/webhook/whatsapp", content=corpo, headers=_assinar(corpo, settings))

    assert cliente.baixados == ["media-99"]
    assert stt.chamadas[0][1] == "audio/ogg; codecs=opus"
    assert grafo.estados[0]["mensagem_texto"] == "I ate lunch"
    assert grafo.estados[0]["mensagem_era_audio"] is True
    # Resposta em áudio: sintetizada e enviada como mídia, não como texto.
    assert tts.textos == ["Sounds good!"]
    assert [mime for _, _, mime in cliente.audios] == ["audio/ogg; codecs=opus"]
    assert cliente.textos == []


def test_audio_com_transcricao_vazia_pede_repeticao(
    aluno: Usuario,
    settings: Settings,
    montar_deps: Callable[..., DependenciasWebhook],
    cliente_http: Callable[[DependenciasWebhook], TestClient],
) -> None:
    grafo = GrafoFalso({"respostas": [Resposta(tipo="texto", texto="nunca")]})
    cliente = ClienteFalso()
    deps = montar_deps(grafo=grafo, cliente=cliente, stt=STTFalso("   "))
    corpo = _envelope(_msg_audio())

    cliente_http(deps).post("/webhook/whatsapp", content=corpo, headers=_assinar(corpo, settings))

    assert [texto for _, texto in cliente.textos] == [MSG_AUDIO_FALHOU]
    assert grafo.estados == []


def test_tipo_nao_suportado_orienta_o_aluno(
    aluno: Usuario,
    settings: Settings,
    montar_deps: Callable[..., DependenciasWebhook],
    cliente_http: Callable[[DependenciasWebhook], TestClient],
) -> None:
    cliente = ClienteFalso()
    deps = montar_deps(cliente=cliente)
    corpo = _envelope({"from": TELEFONE, "id": "wamid.img", "type": "image", "image": {"id": "i"}})

    cliente_http(deps).post("/webhook/whatsapp", content=corpo, headers=_assinar(corpo, settings))

    assert [texto for _, texto in cliente.textos] == [MSG_TIPO_NAO_SUPORTADO]


def test_falha_no_turno_nao_derruba_a_resposta_a_meta(
    aluno: Usuario,
    settings: Settings,
    montar_deps: Callable[..., DependenciasWebhook],
    cliente_http: Callable[[DependenciasWebhook], TestClient],
) -> None:
    class GrafoQuebrado:
        async def ainvoke(self, estado: Any, config: Any = None) -> dict[str, Any]:
            raise RuntimeError("provedor fora do ar")

    deps = montar_deps(grafo=GrafoQuebrado())
    corpo = _envelope(_msg_texto("hello", "wamid.falha"))

    resp = cliente_http(deps).post(
        "/webhook/whatsapp", content=corpo, headers=_assinar(corpo, settings)
    )
    assert resp.status_code == 200


def test_handshake_de_verificacao(
    montar_deps: Callable[..., DependenciasWebhook],
    cliente_http: Callable[[DependenciasWebhook], TestClient],
    settings: Settings,
) -> None:
    http = cliente_http(montar_deps())
    resp = http.get(
        "/webhook/whatsapp",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": settings.whatsapp_verify_token,
            "hub.challenge": "12345",
        },
    )
    assert resp.status_code == 200
    assert resp.json() == "12345"

    negado = http.get(
        "/webhook/whatsapp",
        params={"hub.mode": "subscribe", "hub.verify_token": "errado", "hub.challenge": "1"},
    )
    assert negado.status_code == 403


# ------------------------------------------------------------------ envio (cliente)
async def test_enviar_respostas_usa_tts_quando_ha_chave() -> None:
    cliente, tts = ClienteFalso(), TTSFalso()
    respostas = [
        Resposta(tipo="correcao", texto="Correção"),
        Resposta(tipo="audio", texto="Let's talk about food."),
    ]

    enviados = await enviar_respostas(
        cliente, "+5567999998888", respostas, tts=tts, chaves_voz={"elevenlabs": "el-token"}
    )

    assert len(enviados) == 2
    assert [texto for _, texto in cliente.textos] == ["Correção"]
    assert cliente.audios[0][1] == b"binario-ogg"
    assert cliente.audios[0][2] == "audio/ogg; codecs=opus"


async def test_enviar_respostas_degrada_para_texto_sem_tts() -> None:
    cliente = ClienteFalso()
    respostas = [Resposta(tipo="audio", texto="Let's talk about food.")]

    await enviar_respostas(cliente, "+5567999998888", respostas)

    assert cliente.audios == []
    assert [texto for _, texto in cliente.textos] == ["Let's talk about food."]


async def test_enviar_respostas_degrada_quando_tts_falha() -> None:
    cliente = ClienteFalso()
    tts = TTSFalso(erro=RuntimeError("provedor fora do ar"))

    await enviar_respostas(
        cliente,
        "+5567999998888",
        [Resposta(tipo="audio", texto="Hello!")],
        tts=tts,
        chaves_voz={"elevenlabs": "el-token"},
    )

    assert cliente.audios == []
    assert [texto for _, texto in cliente.textos] == ["Hello!"]


def test_adaptadores_de_voz_saem_das_chaves_do_aluno() -> None:
    """Sem override, o provedor de voz é escolhido pelo token que o aluno cadastrou."""
    stt = stt_do_aluno(ChavesAluno(voz={"fishaudio": "fa-token"}))
    tts = tts_do_aluno({"elevenlabs": "el-token"})

    assert stt is not None and stt.nome == "fishaudio"
    assert tts is not None and tts.nome == "elevenlabs"
    assert stt_do_aluno(ChavesAluno()) is None
    assert tts_do_aluno({}) is None


async def test_enviar_respostas_sem_chave_de_voz_nao_chama_tts() -> None:
    cliente, tts = ClienteFalso(), TTSFalso()

    await enviar_respostas(
        cliente, "+5567999998888", [Resposta(tipo="audio", texto="Hi")], tts=tts, chaves_voz={}
    )

    assert tts.textos == []
    assert [texto for _, texto in cliente.textos] == ["Hi"]


async def test_mensagens_persistidas_no_fluxo_do_webhook(
    aluno: Usuario,
    settings: Settings,
    fabrica_sessao: async_sessionmaker[AsyncSession],
    montar_deps: Callable[..., DependenciasWebhook],
    cliente_http: Callable[[DependenciasWebhook], TestClient],
) -> None:
    deps = montar_deps()
    corpo = _envelope(_msg_texto("hello", "wamid.persistencia"))
    cliente_http(deps).post("/webhook/whatsapp", content=corpo, headers=_assinar(corpo, settings))

    assert await _contar_mensagens(fabrica_sessao, remetente=Remetente.ALUNO) == 1
    assert await _contar_mensagens(fabrica_sessao, remetente=Remetente.AGENTE) == 1
