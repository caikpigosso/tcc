from typing import Annotated

import pytest
from fastapi import Depends, FastAPI
from httpx import AsyncClient, MockTransport, ReadTimeout, Request, Response
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.voice import get_validador_perfil
from app.auth.deps import get_current_user
from app.db import Usuario, get_session
from app.voice.metadata import ValidadorPerfilVoz
from app.voice.preferences import ConfiguracaoVoz
from tests.test_configuracao_voz_api import VozPayload
from tests.test_configuracao_voz_api import aplicativo as aplicativo
from tests.test_configuracao_voz_api import cliente as cliente
from tests.test_configuracao_voz_api import com_chaves as com_chaves
from tests.test_configuracao_voz_api import configurada as configurada
from tests.test_configuracao_voz_api import fabrica as fabrica
from tests.test_configuracao_voz_api import metadados as metadados


@pytest.mark.parametrize("ativo", ['"false"', '"true"', "0", "1"])
def test_json_corrompido_nao_coage_ativacao_para_modo_legado(ativo: str) -> None:
    with pytest.raises(ValidationError) as caught:
        ConfiguracaoVoz.model_validate_json('{"ativo":' + ativo + "}")
    assert caught.value.errors()[0]["type"] == "bool_type"


@pytest.mark.parametrize(
    "campo,valor",
    [
        ("modelo", "inexistente"),
        ("provedor", "openai"),
        ("voice_id", "../secret"),
        ("idioma", "es"),
    ],
)
async def test_combinacao_invalida_preserva_preferencia(
    cliente: AsyncClient,
    configurada: VozPayload,
    campo: str,
    valor: str,
) -> None:
    configurada["configuracao"]["materno"][campo] = valor
    response = await cliente.put("/voz", json=configurada)
    assert response.status_code == 422
    assert (await cliente.get("/voz")).json()["configuracao"]["materno"] is None


@pytest.mark.usefixtures("com_chaves", "metadados")
@pytest.mark.parametrize(
    "status,esperado", [(401, 422), (403, 422), (404, 422), (429, 502), (500, 502), (402, 502)]
)
async def test_provedor_recusa_ou_falha_preserva_configuracao_anterior(
    aplicativo: FastAPI,
    cliente: AsyncClient,
    configurada: VozPayload,
    status: int,
    esperado: int,
) -> None:
    assert (await cliente.put("/voz", json=configurada)).status_code == 200
    previous = (await cliente.get("/voz")).json()

    def falhar(request: Request) -> Response:
        return Response(status, json={"detail": "fish-segredo eleven-segredo"})

    aplicativo.dependency_overrides[get_validador_perfil] = lambda: ValidadorPerfilVoz(
        transport=MockTransport(falhar)
    )
    configurada["idioma_alvo"] = "es"
    configurada["configuracao"]["alvo"]["idioma"] = "es"
    response = await cliente.put("/voz", json=configurada)
    assert response.status_code == esperado
    assert "segredo" not in response.text
    assert (await cliente.get("/voz")).json() == previous


@pytest.mark.usefixtures("com_chaves")
@pytest.mark.parametrize("corpo", ["{", "[]", "null", "{}"])
async def test_metadado_malformado_e_inconclusivo(
    aplicativo: FastAPI,
    cliente: AsyncClient,
    configurada: VozPayload,
    corpo: str,
) -> None:
    aplicativo.dependency_overrides[get_validador_perfil] = lambda: ValidadorPerfilVoz(
        transport=MockTransport(lambda request: Response(200, content=corpo))
    )
    response = await cliente.put("/voz", json=configurada)
    assert response.status_code == 502
    assert (await cliente.get("/voz")).json()["configuracao"]["ativo"] is False


@pytest.mark.usefixtures("com_chaves")
async def test_timeout_nao_vaza_segredo_nem_salva(
    aplicativo: FastAPI,
    cliente: AsyncClient,
    configurada: VozPayload,
) -> None:
    def falhar(request: Request) -> Response:
        raise ReadTimeout("fish-segredo", request=request)

    aplicativo.dependency_overrides[get_validador_perfil] = lambda: ValidadorPerfilVoz(
        transport=MockTransport(falhar)
    )
    response = await cliente.put("/voz", json=configurada)
    assert response.status_code == 502
    assert "fish-segredo" not in response.text


@pytest.mark.usefixtures("com_chaves", "metadados")
async def test_usuario_nao_le_nem_altera_perfis_do_outro(
    aplicativo: FastAPI,
    cliente: AsyncClient,
    configurada: VozPayload,
    fabrica: async_sessionmaker[AsyncSession],
) -> None:
    assert (await cliente.put("/voz", json=configurada)).status_code == 200
    original = (await cliente.get("/voz")).json()
    async with fabrica() as session:
        session.add(
            Usuario(
                id="outro",
                nome="Outro",
                email="outro@example.com",
                telefone_whatsapp="+5567999990001",
                senha_hash="hash",
            )
        )
        await session.commit()

    async def outro(session: Annotated[AsyncSession, Depends(get_session)]) -> Usuario:
        usuario = await session.get(Usuario, "outro")
        assert usuario is not None
        return usuario

    anterior = aplicativo.dependency_overrides[get_current_user]
    aplicativo.dependency_overrides[get_current_user] = outro
    assert (await cliente.get("/voz?usuario_id=aluno")).json()["configuracao"]["materno"] is None
    response = await cliente.put(
        "/voz?usuario_id=aluno",
        json={
            "idioma_materno": "pt-BR",
            "idioma_alvo": "fr",
            "configuracao": {},
        },
    )
    assert response.status_code == 200
    aplicativo.dependency_overrides[get_current_user] = anterior
    assert (await cliente.get("/voz")).json() == original


@pytest.mark.usefixtures("com_chaves", "metadados")
async def test_mesmo_provedor_conserva_modelos_e_vozes_independentes(
    cliente: AsyncClient,
    configurada: VozPayload,
) -> None:
    configurada["configuracao"]["alvo"] = {
        "provedor": "fishaudio",
        "modelo": "s2.1-pro",
        "voice_id": "fish-en",
        "idioma": "en",
    }
    response = await cliente.put("/voz", json=configurada)
    assert response.status_code == 200
    restored = (await cliente.get("/voz")).json()["configuracao"]
    assert restored["materno"]["modelo"] == "s2-pro"
    assert restored["alvo"]["modelo"] == "s2.1-pro"
    assert restored["materno"]["voice_id"] == "voz-pt"
    assert restored["alvo"]["voice_id"] == "fish-en"
