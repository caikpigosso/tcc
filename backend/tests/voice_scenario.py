"""Cenário isolado reutilizado na integração e na inspeção manual do painel."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

import httpx
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.api.router import router
from app.api.voice import get_validador_perfil
from app.auth import create_access_token, hash_password
from app.config import Settings, get_settings
from app.crypto import TokenCipher
from app.db import Base, ConfiguracaoAPI, Usuario, get_session
from app.voice.metadata import ValidadorPerfilVoz

USUARIO = "qa-voz"
FISH_VOZ = "0123456789abcdef0123456789abcdef"
ELEVEN_VOZ = "21m00Tcm4TlvDq8ikWAM"
CONFIGURACAO = {
    "idioma_materno": "pt-BR",
    "idioma_alvo": "en",
    "configuracao": {
        "ativo": True,
        "materno": {
            "provedor": "fishaudio",
            "modelo": "s2-pro",
            "voice_id": FISH_VOZ,
            "idioma": "pt-BR",
        },
        "alvo": {
            "provedor": "elevenlabs",
            "modelo": "eleven_flash_v2_5",
            "voice_id": ELEVEN_VOZ,
            "idioma": "en",
        },
        "agentes": {"tutor": "bilingue", "apoio": "materno", "correcao": "materno"},
    },
}


def metadados(request: httpx.Request) -> httpx.Response:
    """Respostas de metadados fictícias: nenhuma requisição sai da máquina."""
    if request.url.path == f"/model/{FISH_VOZ}":
        return httpx.Response(
            200,
            json={
                "_id": FISH_VOZ,
                "type": "tts",
                "state": "trained",
                "languages": ["pt", "en"],
                "dmca_taken_down": False,
            },
        )
    if request.url.path == f"/v1/voices/{ELEVEN_VOZ}":
        return httpx.Response(
            200,
            json={
                "voice_id": ELEVEN_VOZ,
                "name": "Voz de teste",
                "verified_languages": [{"language": "en", "model_id": "eleven_flash_v2_5"}],
            },
        )
    if request.url.path == "/v1/models":
        return httpx.Response(
            200,
            json=[
                {
                    "model_id": "eleven_flash_v2_5",
                    "can_do_text_to_speech": True,
                    "languages": [{"language_id": "en"}, {"language_id": "pt"}],
                }
            ],
        )
    return httpx.Response(404, json={"detail": "Recurso ausente no cenário de teste"})


@dataclass(frozen=True, slots=True)
class CenarioVoz:
    app: FastAPI
    fabrica: async_sessionmaker[AsyncSession]
    settings: Settings
    jwt: str


@asynccontextmanager
async def cenario_voz() -> AsyncIterator[CenarioVoz]:
    """API e autenticação reais, SQLite descartável e provedores externos isolados."""
    settings = Settings(_env_file=None, JWT_SECRET="qa-voz-isolado-chave-de-32-bytes-minimo")
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        fabrica = async_sessionmaker(engine, expire_on_commit=False)
        cipher = TokenCipher(settings.master_key)
        async with fabrica() as session:
            session.add(
                Usuario(
                    id=USUARIO,
                    nome="Aluno de teste",
                    email="voz@example.com",
                    telefone_whatsapp="+5567999990000",
                    senha_hash=hash_password("teste-voz-123"),
                    idioma_materno="pt-BR",
                    idioma_alvo="en",
                    preferencia_audio=True,
                )
            )
            await session.flush()
            session.add(
                ConfiguracaoAPI(
                    usuario_id=USUARIO,
                    token_openai_criptografado=cipher.encrypt("llm-ficticio", USUARIO),
                    token_fishaudio_criptografado=cipher.encrypt("fish-ficticio", USUARIO),
                    token_elevenlabs_criptografado=cipher.encrypt("eleven-ficticio", USUARIO),
                    ultimos4_fishaudio="icio",
                    ultimos4_elevenlabs="icio",
                )
            )
            await session.commit()

        async def sessao() -> AsyncIterator[AsyncSession]:
            async with fabrica() as session:
                yield session

        app = FastAPI()
        app.include_router(router, prefix="/api/v1")
        app.dependency_overrides[get_session] = sessao
        app.dependency_overrides[get_settings] = lambda: settings
        app.dependency_overrides[get_validador_perfil] = lambda: ValidadorPerfilVoz(
            transport=httpx.MockTransport(metadados)
        )
        yield CenarioVoz(app, fabrica, settings, create_access_token(USUARIO, settings.jwt_secret))
    finally:
        await engine.dispose()
