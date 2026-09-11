from collections.abc import AsyncIterator
from typing import Annotated, TypedDict

import pytest
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient, MockTransport, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.api.router import router
from app.auth.deps import get_current_user
from app.config import get_settings
from app.crypto import TokenCipher
from app.db import Base, ConfiguracaoAPI, Usuario, get_session


class PerfilPayload(TypedDict):
    provedor: str
    modelo: str
    voice_id: str
    idioma: str


class ConfigPayload(TypedDict, total=False):
    ativo: bool
    materno: PerfilPayload
    alvo: PerfilPayload
    agentes: dict[str, str]


class VozPayload(TypedDict):
    idioma_materno: str
    idioma_alvo: str
    configuracao: ConfigPayload


@pytest.fixture
def configurada() -> VozPayload:
    return {
        "idioma_materno": "pt-BR",
        "idioma_alvo": "en",
        "configuracao": {
            "ativo": True,
            "materno": {
                "provedor": "fishaudio",
                "modelo": "s2-pro",
                "voice_id": "voz-pt",
                "idioma": "pt-BR",
            },
            "alvo": {
                "provedor": "elevenlabs",
                "modelo": "eleven_multilingual_v2",
                "voice_id": "voz-en",
                "idioma": "en",
            },
        },
    }


@pytest.fixture
async def fabrica() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions() as session:
        session.add(
            Usuario(
                id="aluno",
                nome="Aluno",
                email="aluno@example.com",
                telefone_whatsapp="+5567999990000",
                senha_hash="hash",
            )
        )
        await session.commit()
    yield sessions
    await engine.dispose()


@pytest.fixture
def aplicativo(fabrica: async_sessionmaker[AsyncSession]) -> FastAPI:
    async def session() -> AsyncIterator[AsyncSession]:
        async with fabrica() as current:
            yield current

    async def user(current: Annotated[AsyncSession, Depends(get_session)]) -> Usuario:
        aluno = await current.get(Usuario, "aluno")
        assert aluno is not None
        return aluno

    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_session] = session
    app.dependency_overrides[get_current_user] = user
    return app


@pytest.fixture
async def cliente(aplicativo: FastAPI) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(
        transport=ASGITransport(app=aplicativo), base_url="http://test"
    ) as client:
        yield client


async def test_legado_permanece_inativo_sem_inventar_perfis(cliente: AsyncClient) -> None:
    response = await cliente.get("/voz")
    assert response.status_code == 200
    assert response.json()["configuracao"] == {
        "ativo": False,
        "materno": None,
        "alvo": None,
        "agentes": {"tutor": "bilingue", "apoio": "materno", "correcao": "materno"},
    }
    assert response.json()["prontidao"]["materno"]["pronto"] is False


async def test_catalogo_exige_autenticacao(aplicativo: FastAPI, cliente: AsyncClient) -> None:
    aplicativo.dependency_overrides.pop(get_current_user)
    response = await cliente.get("/voz/catalogo")
    assert response.status_code == 401


async def test_salva_idiomas_e_politicas_sem_habilitar_voz(cliente: AsyncClient) -> None:
    response = await cliente.put(
        "/voz",
        json={
            "idioma_materno": "pt-BR",
            "idioma_alvo": "es",
            "configuracao": {
                "ativo": False,
                "agentes": {
                    "tutor": "alvo",
                    "apoio": "bilingue",
                    "correcao": "materno",
                },
            },
        },
    )
    assert response.status_code == 200
    persisted = (await cliente.get("/voz")).json()
    assert persisted["idioma_alvo"] == "es"
    assert persisted["configuracao"]["agentes"]["tutor"] == "alvo"
    assert (await cliente.get("/me")).json()["idioma_alvo"] == "es"


@pytest.mark.parametrize("materno,alvo", [("", "en"), ("pt-BR", "pt"), ("pt-BR", "xx")])
async def test_rejeita_idiomas_invalidos_sem_alterar_perfil(
    cliente: AsyncClient,
    materno: str,
    alvo: str,
) -> None:
    response = await cliente.put(
        "/voz",
        json={
            "idioma_materno": materno,
            "idioma_alvo": alvo,
            "configuracao": {},
        },
    )
    assert response.status_code == 422
    assert (await cliente.get("/me")).json()["idioma_alvo"] == "en"


async def test_ativacao_exige_os_dois_perfis(cliente: AsyncClient) -> None:
    response = await cliente.put(
        "/voz",
        json={
            "idioma_materno": "pt-BR",
            "idioma_alvo": "en",
            "configuracao": {"ativo": True},
        },
    )
    assert response.status_code == 422


async def test_ativacao_exige_chave_do_provedor(
    cliente: AsyncClient, configurada: VozPayload
) -> None:
    response = await cliente.put("/voz", json=configurada)
    assert response.status_code == 422
    assert (await cliente.get("/voz")).json()["configuracao"]["ativo"] is False


async def test_rejeita_politica_de_agente_interno(
    cliente: AsyncClient, configurada: VozPayload
) -> None:
    configurada["configuracao"]["agentes"] = {"intent": "alvo"}
    response = await cliente.put("/voz", json=configurada)
    assert response.status_code == 422


@pytest.fixture
async def com_chaves(fabrica: async_sessionmaker[AsyncSession]) -> None:
    cipher = TokenCipher(get_settings().master_key)
    async with fabrica() as session:
        session.add(
            ConfiguracaoAPI(
                usuario_id="aluno",
                token_fishaudio_criptografado=cipher.encrypt("fish-segredo", "aluno"),
                token_elevenlabs_criptografado=cipher.encrypt("eleven-segredo", "aluno"),
            )
        )
        await session.commit()


@pytest.fixture
def metadados(aplicativo: FastAPI) -> list[Request]:
    from app.api.voice import get_validador_perfil
    from app.voice.metadata import ValidadorPerfilVoz

    chamadas: list[Request] = []

    def responder(request: Request) -> Response:
        chamadas.append(request)
        assert request.method == "GET"
        if request.url.path == "/v1/models":
            return Response(
                200,
                json=[
                    {
                        "model_id": "eleven_multilingual_v2",
                        "can_do_text_to_speech": True,
                        "languages": [{"language_id": "pt"}, {"language_id": "en"}],
                    }
                ],
            )
        if request.url.host == "api.fish.audio":
            return Response(
                200,
                json={
                    "_id": request.url.path.split("/")[-1],
                    "type": "tts",
                    "state": "created",
                    "dmca_taken_down": False,
                },
            )
        return Response(200, json={"voice_id": request.url.path.split("/")[-1]})

    aplicativo.dependency_overrides[get_validador_perfil] = lambda: ValidadorPerfilVoz(
        transport=MockTransport(responder)
    )
    return chamadas


@pytest.mark.usefixtures("com_chaves")
async def test_salva_perfis_independentes_e_confere_apenas_metadados(
    cliente: AsyncClient,
    configurada: VozPayload,
    metadados: list[Request],
) -> None:
    response = await cliente.put("/voz", json=configurada)
    assert response.status_code == 200
    restored = (await cliente.get("/voz")).json()
    assert restored["configuracao"]["materno"] == configurada["configuracao"]["materno"]
    assert restored["configuracao"]["alvo"] == configurada["configuracao"]["alvo"]
    assert restored["prontidao"]["materno"]["pronto"] is True
    assert restored["prontidao"]["alvo"]["pronto"] is True
    assert len(metadados) == 3
    assert "segredo" not in response.text


@pytest.mark.usefixtures("com_chaves", "metadados")
async def test_remocao_de_chave_mantem_preferencia_mas_indisponibiliza_perfil(
    cliente: AsyncClient,
    configurada: VozPayload,
) -> None:
    assert (await cliente.put("/voz", json=configurada)).status_code == 200
    await cliente.delete("/tokens/fishaudio")
    restored = (await cliente.get("/voz")).json()
    assert restored["configuracao"]["materno"]["voice_id"] == "voz-pt"
    assert restored["prontidao"]["materno"]["pronto"] is False
    assert restored["prontidao"]["alvo"]["pronto"] is True


@pytest.mark.usefixtures("com_chaves", "metadados")
async def test_edicao_de_idioma_em_me_exige_revalidar_perfil(
    cliente: AsyncClient,
    configurada: VozPayload,
) -> None:
    assert (await cliente.put("/voz", json=configurada)).status_code == 200
    await cliente.patch("/me", json={"idioma_alvo": "es"})
    restored = (await cliente.get("/voz")).json()
    assert restored["prontidao"]["alvo"]["pronto"] is False
    assert restored["prontidao"]["materno"]["pronto"] is True
