"""Schemas Pydantic da API REST (entrada/saída)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field

Provedor = Literal["openai", "anthropic", "deepseek", "elevenlabs", "fishaudio"]


class RegistroIn(BaseModel):
    nome: str = Field(min_length=2, max_length=150)
    email: EmailStr
    telefone_whatsapp: str = Field(pattern=r"^\+[1-9]\d{7,14}$", description="E.164")
    senha: str = Field(min_length=8, max_length=128)
    idioma_alvo: str = "en"
    idioma_materno: str = "pt-BR"


class LoginIn(BaseModel):
    email: EmailStr
    senha: str


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"


class UsuarioOut(BaseModel):
    id: str
    nome: str
    email: EmailStr
    telefone_whatsapp: str
    idioma_alvo: str
    idioma_materno: str
    fuso_horario: str
    preferencia_audio: bool

    model_config = {"from_attributes": True}


class PerfilPatch(BaseModel):
    """Campos do perfil que o aluno pode alterar; os omitidos ficam como estão."""

    nome: str | None = Field(default=None, min_length=2, max_length=150)
    idioma_alvo: str | None = None
    idioma_materno: str | None = None
    fuso_horario: str | None = None
    preferencia_audio: bool | None = Field(
        default=None, description="Receber as respostas do tutor em áudio (SPEC-RF01 §4)."
    )


class TokenProvedorIn(BaseModel):
    token: str = Field(min_length=8, max_length=512)


class TokenProvedorOut(BaseModel):
    provedor: Provedor
    ativo: bool
    ultimos4: str | None
    atualizado_em: datetime | None


class SessaoIn(BaseModel):
    data_agendada: datetime
    topico_contexto: str | None = None
    recorrencia: Literal["diaria", "semanal"] | None = None


class SessaoOut(BaseModel):
    id: str
    data_agendada: datetime
    status: str
    topico_contexto: str | None
    recorrencia: str | None

    model_config = {"from_attributes": True}


class MaterialIn(BaseModel):
    url: str = Field(pattern=r"^https?://")


class MaterialOut(BaseModel):
    url_origem: str
    titulo: str | None
    status: str
    criado_em: datetime


class MensagemOut(BaseModel):
    id: str
    remetente: str
    tipo_conteudo: str
    conteudo_texto: str | None
    enviada_em: datetime

    model_config = {"from_attributes": True}


class ResumoOut(BaseModel):
    sessoes_agendadas: int
    correcoes_semana: int
    materiais_cadastrados: int
    proxima_sessao: SessaoOut | None
