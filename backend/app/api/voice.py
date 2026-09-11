from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, ValidationError, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import CurrentUser
from app.config import Settings, get_settings
from app.crypto import CryptoError, TokenCipher
from app.db import ConfiguracaoAPI, Usuario, get_session
from app.voice.base import VoiceError
from app.voice.catalog import CATALOGO, CODIGOS_IDIOMA, CatalogoVoz, validar_perfil
from app.voice.metadata import PerfilVozRecusado, ValidadorPerfilVoz
from app.voice.preferences import ConfiguracaoVoz, ConfiguracaoVozInvalida, PerfilVoz, ProvedorVoz

router = APIRouter(prefix="/voz", tags=["voz"])


def get_validador_perfil() -> ValidadorPerfilVoz:
    return ValidadorPerfilVoz()


def token_cifrado(config: ConfiguracaoAPI | None, provedor: ProvedorVoz) -> str | None:
    if config is None:
        return None
    return {
        "fishaudio": config.token_fishaudio_criptografado,
        "elevenlabs": config.token_elevenlabs_criptografado,
    }[provedor]


class VozIn(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    idioma_materno: str
    idioma_alvo: str
    configuracao: ConfiguracaoVoz

    @model_validator(mode="after")
    def conferir_idiomas(self) -> VozIn:
        if self.idioma_materno not in CODIGOS_IDIOMA or self.idioma_alvo not in CODIGOS_IDIOMA:
            raise ConfiguracaoVozInvalida("Escolha dois idiomas disponíveis no catálogo.")
        if self.idioma_materno == self.idioma_alvo:
            raise ConfiguracaoVozInvalida(
                "Os idiomas materno e em aprendizado devem ser diferentes."
            )
        for perfil, idioma in (
            (self.configuracao.materno, self.idioma_materno),
            (self.configuracao.alvo, self.idioma_alvo),
        ):
            if perfil is not None:
                validar_perfil(perfil)
                if perfil.idioma != idioma:
                    raise ConfiguracaoVozInvalida("Revalide a voz para o idioma selecionado.")
        return self


class ProntidaoPerfil(BaseModel):
    model_config = ConfigDict(frozen=True)
    pronto: bool
    motivo: str | None = None


class ProntidaoVoz(BaseModel):
    model_config = ConfigDict(frozen=True)
    materno: ProntidaoPerfil
    alvo: ProntidaoPerfil


class VozOut(BaseModel):
    model_config = ConfigDict(frozen=True)
    idioma_materno: str
    idioma_alvo: str
    configuracao: ConfiguracaoVoz
    prontidao: ProntidaoVoz


def resposta_voz(usuario: Usuario) -> VozOut:
    try:
        config = (
            ConfiguracaoVoz.model_validate_json(usuario.configuracao_voz_json)
            if usuario.configuracao_voz_json
            else ConfiguracaoVoz()
        )
        motivo = "Configure e valide este perfil para ativar a voz."
    except ValidationError:
        config = ConfiguracaoVoz()
        motivo = "Configuração inválida. Salve novamente os perfis."

    def prontidao(perfil: PerfilVoz | None, idioma: str) -> ProntidaoPerfil:
        if perfil is None:
            return ProntidaoPerfil(pronto=False, motivo=motivo)
        if perfil.idioma != idioma:
            return ProntidaoPerfil(pronto=False, motivo="O idioma mudou. Revalide este perfil.")
        if not token_cifrado(usuario.configuracao, perfil.provedor):
            return ProntidaoPerfil(pronto=False, motivo="A chave do provedor não está cadastrada.")
        try:
            validar_perfil(perfil)
        except ConfiguracaoVozInvalida:
            return ProntidaoPerfil(
                pronto=False, motivo="O modelo não está disponível para este idioma."
            )
        if not config.ativo:
            return ProntidaoPerfil(
                pronto=False, motivo="Modo bilíngue desativado. Ative para validar."
            )
        return ProntidaoPerfil(pronto=True)

    return VozOut(
        idioma_materno=usuario.idioma_materno,
        idioma_alvo=usuario.idioma_alvo,
        configuracao=config,
        prontidao=ProntidaoVoz(
            materno=prontidao(config.materno, usuario.idioma_materno),
            alvo=prontidao(config.alvo, usuario.idioma_alvo),
        ),
    )


@router.get("/catalogo")
async def catalogo(usuario: CurrentUser) -> CatalogoVoz:
    return CATALOGO


@router.get("")
async def obter(
    usuario: CurrentUser, session: Annotated[AsyncSession, Depends(get_session)]
) -> VozOut:
    await session.refresh(usuario, attribute_names=["configuracao"])
    return resposta_voz(usuario)


@router.put("")
async def salvar(
    dados: VozIn,
    usuario: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    validador: Annotated[ValidadorPerfilVoz, Depends(get_validador_perfil)],
) -> VozOut:
    await session.refresh(usuario, attribute_names=["configuracao"])
    if dados.configuracao.ativo:
        for perfil in (dados.configuracao.materno, dados.configuracao.alvo):
            if perfil is not None:
                cifrado = token_cifrado(usuario.configuracao, perfil.provedor)
                if not cifrado:
                    raise HTTPException(
                        422, f"Cadastre uma chave de {perfil.provedor} para ativar esta voz."
                    )
                try:
                    token = TokenCipher(settings.master_key).decrypt(cifrado, usuario.id)
                    await validador.validar(perfil, token)
                except (PerfilVozRecusado, CryptoError) as exc:
                    raise HTTPException(
                        422, "Confira a chave e o acesso à voz e ao modelo selecionados."
                    ) from exc
                except VoiceError as exc:
                    raise HTTPException(
                        502,
                        "Não foi possível conferir a voz agora. Nada foi salvo; tente novamente.",
                    ) from exc
    usuario.idioma_materno = dados.idioma_materno
    usuario.idioma_alvo = dados.idioma_alvo
    usuario.configuracao_voz_json = dados.configuracao.model_dump_json()
    await session.commit()
    return resposta_voz(usuario)
