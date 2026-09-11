"""Schemas Pydantic da API REST (entrada/saída)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field

Provedor = Literal[
    "openai",
    "anthropic",
    "deepseek",
    "kimi",
    "glm",
    "elevenlabs",
    "fishaudio",
]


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


class AgenteIn(BaseModel):
    nome: str = Field(min_length=1, max_length=150)
    identificador: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9][a-z0-9._-]*$")
    idioma: str = Field(min_length=2, max_length=10)


class AgentePatch(BaseModel):
    """Campos opcionais: só o que vier no corpo é alterado."""

    nome: str | None = Field(default=None, min_length=1, max_length=150)
    idioma: str | None = Field(default=None, min_length=2, max_length=10)


class AgenteOut(BaseModel):
    id: str
    nome: str
    identificador: str
    idioma: str
    tipo: str
    ativo: bool

    model_config = {"from_attributes": True}


class SessaoIn(BaseModel):
    # Obrigatório desde a ADR-010: todo agendamento aponta para um agente.
    agente_id: str
    data_agendada: datetime
    topico_contexto: str | None = None
    recorrencia: Literal["diaria", "semanal"] | None = None


class SessaoOut(BaseModel):
    id: str
    agente_id: str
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


class PontoDiarioOut(BaseModel):
    """Um dia do calendário **do aluno** na série de prática.

    A série vem preenchida de ponta a ponta: dias sem prática aparecem zerados,
    para o gráfico não precisar inventar buracos.
    """

    dia: date
    mensagens_aluno: int
    audios_aluno: int = Field(description="Subconjunto de mensagens_aluno enviado como áudio.")
    correcoes: int


class TaxaCorrecaoOut(BaseModel):
    """Correções recebidas a cada 100 mensagens do aluno num intervalo.

    Contagem bruta de correções não mede progresso: quem conversa mais é
    corrigido mais. Normalizar pelo volume é o que torna dois períodos
    comparáveis. Quando o intervalo tem menos de ``amostra_minima`` mensagens,
    ``taxa_por_100`` vem nula — três mensagens e uma correção não são "33%",
    são ruído.
    """

    inicio: date
    fim: date
    mensagens_aluno: int
    correcoes: int
    taxa_por_100: float | None
    amostra_suficiente: bool


class TendenciaOut(BaseModel):
    """Primeira metade da janela contra a segunda: o aluno está sendo menos corrigido?

    ``variacao_por_100`` é ``recente - anterior``; **negativo é melhora**. Só é
    calculada quando as duas metades têm amostra suficiente.
    """

    anterior: TaxaCorrecaoOut
    recente: TaxaCorrecaoOut
    variacao_por_100: float | None
    amostra_suficiente: bool


class MetricasOut(BaseModel):
    """Métricas de desempenho do aluno, prontas para desenhar."""

    inicio: date
    fim: date
    dias: int
    fuso_horario: str = Field(description="Fuso usado para cortar os dias da série.")
    amostra_minima: int = Field(
        description="Mensagens do aluno exigidas para um período render taxa."
    )
    mensagens_aluno: int
    audios_aluno: int
    correcoes: int
    proporcao_audio: float | None = Field(description="0 a 1; nulo sem mensagens na janela.")
    dias_ativos: int
    sequencia_atual: int
    melhor_sequencia: int
    taxa_correcao: TaxaCorrecaoOut
    tendencia: TendenciaOut
    serie: list[PontoDiarioOut]
