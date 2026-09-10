"""Rotas /tokens: gestão dos tokens de API do aluno (RF06).

Antes de cifrar e salvar, o token passa por uma conferência barata no próprio
provedor (SPEC-RF06 §7). O token do aluno nunca sai daqui: não vai para log, não
volta no corpo da resposta e não aparece em mensagem de erro — só os quatro
últimos caracteres, guardados para exibição no dashboard.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Annotated, Protocol

import httpx
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas import Provedor, TokenProvedorIn, TokenProvedorOut
from app.auth.deps import CurrentUser
from app.config import Settings, get_settings
from app.crypto import TokenCipher
from app.db import ConfiguracaoAPI, get_session
from app.llm.base import LLMError
from app.llm.providers import (
    AnthropicProvider,
    ChaveInvalida,
    DeepseekProvider,
    GlmProvider,
    KimiProvider,
    OpenaiProvider,
    redigir,
)
from app.voice import ChaveVozInvalida, ElevenLabsSTT, FishAudioSTT, VoiceError

log = logging.getLogger(__name__)

router = APIRouter(prefix="/tokens", tags=["tokens"])

_PROVEDORES: tuple[Provedor, ...] = (
    "openai",
    "anthropic",
    "deepseek",
    "kimi",
    "glm",
    "elevenlabs",
    "fishaudio",
)

#: Falhas em que o provedor recusou a credencial — culpa do aluno, dá para corrigir.
_RECUSA = (ChaveInvalida, ChaveVozInvalida)

#: Falhas inconclusivas (timeout, rede, 5xx) — culpa do provedor ou da nossa conexão.
_INDISPONIVEL = (LLMError, VoiceError)


class ValidadorDeChave(Protocol):
    """Adaptador capaz de conferir uma credencial com o provedor externo.

    Contrato: ``validar_chave`` retorna em silêncio quando a chave serve, levanta
    ``ChaveInvalida``/``ChaveVozInvalida`` quando o provedor a recusa e
    ``LLMError``/``VoiceError`` quando não houve resposta conclusiva.
    """

    nome: str

    async def validar_chave(self, api_key: str) -> None: ...


def adaptadores_de_validacao(
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, ValidadorDeChave]:
    """Um adaptador por provedor suportado, todos com o mesmo transporte HTTP.

    Para voz basta o adaptador de STT: o endpoint de credencial é da conta, não do
    recurso, e vale igual para STT e TTS. ``transport`` fica ``None`` em produção;
    os testes injetam um ``httpx.MockTransport`` para não tocar a rede.
    """
    return {
        "openai": OpenaiProvider(transport=transport),
        "anthropic": AnthropicProvider(transport=transport),
        "deepseek": DeepseekProvider(transport=transport),
        "kimi": KimiProvider(transport=transport),
        "glm": GlmProvider(transport=transport),
        "elevenlabs": ElevenLabsSTT(transport=transport),
        "fishaudio": FishAudioSTT(transport=transport),
    }


def get_validadores() -> Mapping[str, ValidadorDeChave]:
    """Dependência FastAPI com os adaptadores de conferência de credencial."""
    return adaptadores_de_validacao()


def _col_token(p: str) -> str:
    return f"token_{p}_criptografado"


def _col_ultimos4(p: str) -> str:
    return f"ultimos4_{p}"


async def _config_do_usuario(usuario: CurrentUser, session: AsyncSession) -> ConfiguracaoAPI:
    await session.refresh(usuario, attribute_names=["configuracao"])
    if usuario.configuracao is None:
        usuario.configuracao = ConfiguracaoAPI()
        session.add(usuario.configuracao)
        await session.flush()
    return usuario.configuracao


async def _conferir_no_provedor(
    provedor: Provedor, token: str, validadores: Mapping[str, ValidadorDeChave]
) -> None:
    """Confere a chave no provedor **antes** de qualquer escrita no banco.

    Os dois desfechos ruins viram status diferentes de propósito:

    - **422** quando o provedor recusou a chave. O erro é do aluno e ele corrige no
      próprio formulário.
    - **502** quando a conferência não concluiu (timeout, rede, 5xx). Responder 422
      aqui seria mentir, acusando de errada uma chave que pode estar perfeita; e
      salvar sem conferir daria ao aluno um "salvo com sucesso" que só falharia
      depois, no meio de uma aula. Então nada é salvo e o aluno é convidado a
      tentar de novo.

    A mensagem que chega ao dashboard é fixa: nem o token nem o texto escrito pelo
    provedor entram na resposta HTTP.
    """
    adaptador = validadores.get(provedor)
    if adaptador is None:  # defensivo: o tipo `Provedor` já limita os valores aceitos
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Não há como validar tokens do provedor '{provedor}'.",
        )

    try:
        await adaptador.validar_chave(token)
    except _RECUSA as exc:
        log.info("Provedor %s recusou a chave do aluno: %s", provedor, redigir(str(exc), token))
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"O provedor {provedor} recusou a chave informada. Confira se ela foi copiada "
            "por inteiro e se continua ativa no painel do provedor.",
        ) from exc
    except _INDISPONIVEL as exc:
        log.warning(
            "Não foi possível validar a chave em %s: %s", provedor, redigir(str(exc), token)
        )
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            f"Não foi possível falar com o provedor {provedor} para conferir a chave agora. "
            "Nada foi salvo; tente novamente em instantes.",
        ) from exc


@router.get("", response_model=list[TokenProvedorOut])
async def listar(
    usuario: CurrentUser, session: Annotated[AsyncSession, Depends(get_session)]
) -> list[TokenProvedorOut]:
    cfg = await _config_do_usuario(usuario, session)
    return [
        TokenProvedorOut(
            provedor=p,
            ativo=bool(getattr(cfg, _col_token(p))),
            ultimos4=getattr(cfg, _col_ultimos4(p)),
            atualizado_em=cfg.atualizado_em,
        )
        for p in _PROVEDORES
    ]


@router.put("/{provedor}", response_model=TokenProvedorOut)
async def salvar(
    provedor: Provedor,
    dados: TokenProvedorIn,
    usuario: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    validadores: Annotated[Mapping[str, ValidadorDeChave], Depends(get_validadores)],
) -> TokenProvedorOut:
    """Valida a chave no provedor e, só então, cifra e salva (SPEC-RF06 §7)."""
    await _conferir_no_provedor(provedor, dados.token, validadores)
    cipher = TokenCipher(settings.master_key)
    cfg = await _config_do_usuario(usuario, session)
    setattr(cfg, _col_token(provedor), cipher.encrypt(dados.token, usuario.id))
    setattr(cfg, _col_ultimos4(provedor), TokenCipher.ultimos4(dados.token))
    await session.commit()
    await session.refresh(cfg)
    return TokenProvedorOut(
        provedor=provedor,
        ativo=True,
        ultimos4=getattr(cfg, _col_ultimos4(provedor)),
        atualizado_em=cfg.atualizado_em,
    )


@router.delete("/{provedor}", status_code=status.HTTP_204_NO_CONTENT)
async def remover(
    provedor: Provedor,
    usuario: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> None:
    cfg = await _config_do_usuario(usuario, session)
    if not getattr(cfg, _col_token(provedor)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Token não cadastrado.")
    setattr(cfg, _col_token(provedor), None)
    setattr(cfg, _col_ultimos4(provedor), None)
    await session.commit()
