import pytest
from httpx import MockTransport, Request, Response

from app.voice.metadata import PerfilVozRecusado, ValidadorPerfilVoz
from app.voice.preferences import PerfilVoz


@pytest.mark.parametrize(
    "recurso",
    [
        {"_id": "outra-voz", "type": "tts"},
        {"_id": "voz", "type": "svc"},
        {"_id": "voz", "type": "tts", "dmca_taken_down": True},
    ],
)
async def test_fish_recusa_recurso_diferente_incompativel_ou_removido(recurso: dict) -> None:
    validador = ValidadorPerfilVoz(
        transport=MockTransport(lambda request: Response(200, json=recurso))
    )
    with pytest.raises(PerfilVozRecusado):
        await validador.validar(
            PerfilVoz(provedor="fishaudio", modelo="s2-pro", voice_id="voz", idioma="pt-BR"),
            "secret",
        )


@pytest.mark.parametrize(
    "modelo,tts,idioma",
    [
        ("outro-modelo", True, "en"),
        ("eleven_v3", False, "en"),
        ("eleven_v3", True, "pt"),
    ],
)
async def test_eleven_recusa_modelo_sem_sintese_ou_sem_idioma(
    modelo: str, tts: bool, idioma: str
) -> None:
    def responder(request: Request) -> Response:
        assert request.headers["xi-api-key"] == "secret"
        return Response(
            200,
            json=[
                {
                    "model_id": modelo,
                    "can_do_text_to_speech": tts,
                    "languages": [{"language_id": idioma}],
                }
            ],
        )

    with pytest.raises(PerfilVozRecusado):
        await ValidadorPerfilVoz(transport=MockTransport(responder)).validar(
            PerfilVoz(provedor="elevenlabs", modelo="eleven_v3", voice_id="voz", idioma="en"),
            "secret",
        )
