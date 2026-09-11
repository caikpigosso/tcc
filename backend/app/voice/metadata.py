from __future__ import annotations

import httpx
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError
from typing_extensions import assert_never

from app.voice.base import VoiceError
from app.voice.preferences import PerfilVoz
from app.voice.stt import (
    TIMEOUT_VALIDACAO,
    cabecalhos_elevenlabs,
    cabecalhos_fishaudio,
    idioma_base,
)


class PerfilVozRecusado(VoiceError):
    pass


class VozFish(BaseModel):
    model_config = ConfigDict(frozen=True)
    id: str = Field(alias="_id")
    type: str
    dmca_taken_down: bool = False


class VozEleven(BaseModel):
    model_config = ConfigDict(frozen=True)
    voice_id: str


class IdiomaEleven(BaseModel):
    model_config = ConfigDict(frozen=True)
    language_id: str


class ModeloEleven(BaseModel):
    model_config = ConfigDict(frozen=True)
    model_id: str
    can_do_text_to_speech: bool
    languages: tuple[IdiomaEleven, ...]


class ValidadorPerfilVoz:
    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport

    async def validar(self, perfil: PerfilVoz, api_key: str) -> None:
        try:
            async with httpx.AsyncClient(
                transport=self._transport, timeout=TIMEOUT_VALIDACAO
            ) as client:
                match perfil.provedor:
                    case "fishaudio":
                        response = await client.get(
                            f"https://api.fish.audio/model/{perfil.voice_id}",
                            headers=cabecalhos_fishaudio(api_key),
                        )
                        self._conferir_status(response, perfil)
                        voice = VozFish.model_validate_json(response.content)
                        if (
                            voice.id != perfil.voice_id
                            or voice.type != "tts"
                            or voice.dmca_taken_down
                        ):
                            raise PerfilVozRecusado(
                                perfil.provedor, "A voz selecionada está indisponível."
                            )
                    case "elevenlabs":
                        models_response = await client.get(
                            "https://api.elevenlabs.io/v1/models",
                            headers=cabecalhos_elevenlabs(api_key),
                        )
                        self._conferir_status(models_response, perfil)
                        models = TypeAdapter(list[ModeloEleven]).validate_json(
                            models_response.content
                        )
                        if not any(
                            model.model_id == perfil.modelo
                            and model.can_do_text_to_speech
                            and idioma_base(perfil.idioma)
                            in {language.language_id for language in model.languages}
                            for model in models
                        ):
                            raise PerfilVozRecusado(
                                perfil.provedor, "Modelo indisponível para este idioma."
                            )
                        response = await client.get(
                            f"https://api.elevenlabs.io/v1/voices/{perfil.voice_id}",
                            headers=cabecalhos_elevenlabs(api_key),
                        )
                        self._conferir_status(response, perfil)
                        eleven_voice = VozEleven.model_validate_json(response.content)
                        if eleven_voice.voice_id != perfil.voice_id:
                            raise PerfilVozRecusado(
                                perfil.provedor, "A voz selecionada está indisponível."
                            )
                    case unreachable:
                        assert_never(unreachable)
        except (httpx.TransportError, ValidationError) as exc:
            raise VoiceError(
                perfil.provedor, "Não foi possível conferir os metadados da voz."
            ) from exc

    @staticmethod
    def _conferir_status(response: httpx.Response, perfil: PerfilVoz) -> None:
        if response.status_code in {400, 401, 403, 404, 422}:
            raise PerfilVozRecusado(
                perfil.provedor, "O provedor recusou o acesso ao recurso de voz."
            )
        if not response.is_success:
            raise VoiceError(perfil.provedor, "A conferência de metadados está indisponível.")
