"""Configurações da aplicação, carregadas de variáveis de ambiente / arquivo .env."""

from __future__ import annotations

import base64
from functools import lru_cache
from pathlib import Path
from typing import Annotated

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

_REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Todas as variáveis de ambiente esperadas pelo backend.

    Valores default existem apenas para desenvolvimento local. Em produção,
    todas as chaves sensíveis DEVEM vir do ambiente.
    """

    model_config = SettingsConfigDict(
        env_file=_REPO_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- aplicação ---------------------------------------------------------
    app_env: str = Field(default="dev", alias="APP_ENV")
    app_name: str = "AILang"
    api_prefix: str = "/api/v1"
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default=["http://localhost:5173"], alias="CORS_ORIGINS"
    )

    # --- banco -------------------------------------------------------------
    database_url: str = Field(
        default="postgresql+asyncpg://ailang:ailang@localhost:5432/ailang",
        alias="DATABASE_URL",
    )

    # --- segurança ---------------------------------------------------------
    jwt_secret: str = Field(default="troque-em-producao", alias="JWT_SECRET")
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = Field(default=60, alias="JWT_EXPIRE_MINUTES")
    master_key_b64: str = Field(
        # 32 bytes zerados em base64 — SOMENTE para dev/testes.
        default="AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
        alias="AILANG_MASTER_KEY",
    )

    # --- WhatsApp (Meta Cloud API) ----------------------------------------
    whatsapp_verify_token: str = Field(default="", alias="WHATSAPP_VERIFY_TOKEN")
    whatsapp_app_secret: str = Field(default="", alias="WHATSAPP_APP_SECRET")
    whatsapp_access_token: str = Field(default="", alias="WHATSAPP_ACCESS_TOKEN")
    whatsapp_phone_number_id: str = Field(default="", alias="WHATSAPP_PHONE_NUMBER_ID")
    whatsapp_api_version: str = Field(default="v20.0", alias="WHATSAPP_API_VERSION")

    # Canal de entrada e saída das mensagens (ADR-006):
    #   meta — Meta Cloud API, oficial, via webhook. Exige conta comercial.
    #   qr   — WhatsApp Web pareado por QR Code. Não oficial: o número pode ser
    #          bloqueado. Só para desenvolvimento e demonstração, com chip separado.
    whatsapp_modo: str = Field(default="meta", alias="WHATSAPP_MODO")
    whatsapp_qr_sessao: str = Field(default="ailang", alias="WHATSAPP_QR_SESSAO")
    whatsapp_qr_banco: str = Field(default="", alias="WHATSAPP_QR_BANCO")

    @property
    def usa_qr(self) -> bool:
        """``True`` quando o canal é o WhatsApp Web pareado por QR Code."""
        return self.whatsapp_modo.strip().lower() == "qr"

    # --- LLM / voz ---------------------------------------------------------
    # Ordem de preferência quando o aluno tem mais de um provedor cadastrado.
    llm_preferencia_rapido: Annotated[list[str], NoDecode] = Field(
        default=["deepseek", "kimi", "glm", "openai", "anthropic"],
        alias="LLM_PREFERENCIA_RAPIDO",
    )
    llm_preferencia_forte: Annotated[list[str], NoDecode] = Field(
        default=["anthropic", "openai", "glm", "kimi", "deepseek"],
        alias="LLM_PREFERENCIA_FORTE",
    )
    # Embeddings do RAG (ADR-005): ``local`` roda Qwen3 em CPU sem chave; ``openai`` usa a API.
    # Modelo de cada provedor, por perfil. Ficam aqui, e não no adaptador, porque
    # os identificadores mudam com frequência — trocar de modelo não deveria
    # exigir alterar código. Vazio significa "não configurado": o provedor sai da
    # lista de candidatos em vez de tentar uma chamada que o servidor recusaria.
    openai_modelo_rapido: str = Field(default="gpt-4o-mini", alias="OPENAI_MODELO_RAPIDO")
    openai_modelo_forte: str = Field(default="gpt-4o", alias="OPENAI_MODELO_FORTE")
    deepseek_modelo_rapido: str = Field(default="deepseek-chat", alias="DEEPSEEK_MODELO_RAPIDO")
    deepseek_modelo_forte: str = Field(default="deepseek-chat", alias="DEEPSEEK_MODELO_FORTE")
    anthropic_modelo_rapido: str = Field(default="", alias="ANTHROPIC_MODELO_RAPIDO")
    anthropic_modelo_forte: str = Field(default="", alias="ANTHROPIC_MODELO_FORTE")
    kimi_modelo_rapido: str = Field(default="kimi-k3", alias="KIMI_MODELO_RAPIDO")
    kimi_modelo_forte: str = Field(default="kimi-k3", alias="KIMI_MODELO_FORTE")
    glm_modelo_rapido: str = Field(default="", alias="GLM_MODELO_RAPIDO")
    glm_modelo_forte: str = Field(default="", alias="GLM_MODELO_FORTE")

    # Endereço da API, por provedor. Só faz sentido mexer quando a conta do aluno
    # não está no endpoint padrão: a Z.ai separa cobrança por token da cota da
    # assinatura, e a Moonshot separa por região. Vazio usa o padrão do adaptador.
    kimi_base_url: str = Field(default="", alias="KIMI_BASE_URL")
    glm_base_url: str = Field(default="", alias="GLM_BASE_URL")

    def base_url_de(self, provedor: str) -> str:
        """Endereço configurado para um provedor (``""`` = usa o padrão)."""
        return str(getattr(self, f"{provedor}_base_url", "") or "")

    def modelos_de(self, provedor: str) -> dict[str, str]:
        """Par ``{perfil: modelo}`` de um provedor, sem as entradas em branco."""
        par = {
            "rapido": getattr(self, f"{provedor}_modelo_rapido", ""),
            "forte": getattr(self, f"{provedor}_modelo_forte", ""),
        }
        return {perfil: modelo for perfil, modelo in par.items() if modelo}

    embedding_provider: str = Field(default="local", alias="EMBEDDING_PROVIDER")
    embedding_model: str = Field(default="Qwen/Qwen3-Embedding-0.6B", alias="EMBEDDING_MODEL")
    # Precisa casar com a coluna ``vector(N)`` de ``materiais_contexto`` (migration 0002).
    embedding_dims: int = Field(default=1024, alias="EMBEDDING_DIMS")

    # --- agendador ---------------------------------------------------------
    scheduler_intervalo_segundos: int = Field(default=60, alias="SCHEDULER_INTERVALO_SEGUNDOS")
    fuso_padrao: str = Field(default="America/Campo_Grande", alias="FUSO_PADRAO")

    # --- ciclo de vida da sessão de estudo ---------------------------------
    # As quatro se afinam juntas: a janela define quando uma conversa nova começa,
    # e as outras três decidem quando o sistema desiste de uma sessão parada.
    sessao_janela_minutos: int = Field(default=30, alias="SESSAO_JANELA_MINUTOS")
    sessao_sem_resposta_horas: int = Field(default=24, alias="SESSAO_SEM_RESPOSTA_HORAS")
    sessao_atraso_maximo_horas: int = Field(default=24, alias="SESSAO_ATRASO_MAXIMO_HORAS")
    scheduler_expiracao_intervalo_segundos: int = Field(
        default=900, alias="SCHEDULER_EXPIRACAO_INTERVALO_SEGUNDOS"
    )

    @field_validator(
        "cors_origins", "llm_preferencia_rapido", "llm_preferencia_forte", mode="before"
    )
    @classmethod
    def _split_csv(cls, v: object) -> object:
        if isinstance(v, str):
            return [item.strip() for item in v.split(",") if item.strip()]
        return v

    @model_validator(mode="after")
    def _modo_do_whatsapp_conhecido(self) -> Settings:
        """Erra na subida em vez de escolher um canal por engano."""
        if self.whatsapp_modo.strip().lower() not in {"meta", "qr"}:
            raise ValueError(
                f"WHATSAPP_MODO inválido ({self.whatsapp_modo!r}). Use 'meta' "
                "(Meta Cloud API, oficial) ou 'qr' (WhatsApp Web pareado por QR)."
            )
        return self

    @model_validator(mode="after")
    def _chave_mestra_utilizavel(self) -> Settings:
        """Falha na subida, não no primeiro token que o aluno tentar salvar.

        ``master_key`` só é lida ao cifrar. Sem esta checagem, uma chave ausente
        ou malformada deixa a aplicação subir normalmente e só estoura quando
        alguém salva uma credencial — um 500 no meio do dashboard, longe da
        causa. Aqui o processo nem começa, e a mensagem diz o que fazer.
        """
        try:
            _ = self.master_key
        except Exception as exc:
            raise ValueError(
                f"AILANG_MASTER_KEY inválida: {exc}. Gere uma com: "
                'python3 -c "import base64,os;print(base64.b64encode(os.urandom(32)).decode())"'
            ) from exc
        return self

    @model_validator(mode="after")
    def _atraso_maior_que_intervalo_de_disparo(self) -> Settings:
        """O teto de atraso nunca pode ser menor que o intervalo do disparo.

        Se fosse, o job de expiração marcaria como ``expirada`` justamente as
        sessões que o disparo ainda ia atender no tique seguinte.
        """
        if self.sessao_atraso_maximo_horas * 3600 <= self.scheduler_intervalo_segundos:
            raise ValueError(
                "SESSAO_ATRASO_MAXIMO_HORAS precisa ser maior que "
                "SCHEDULER_INTERVALO_SEGUNDOS, senão a expiração consome as "
                "sessões que o disparo ainda atenderia."
            )
        return self

    @property
    def master_key(self) -> bytes:
        """Chave mestra AES-256 (32 bytes) decodificada de base64."""
        key = base64.b64decode(self.master_key_b64)
        if len(key) != 32:
            raise ValueError("AILANG_MASTER_KEY deve ter exatamente 32 bytes (base64).")
        return key

    @property
    def is_dev(self) -> bool:
        return self.app_env.lower() in {"dev", "development", "local"}


@lru_cache
def get_settings() -> Settings:
    """Instância única de configurações (cacheada)."""
    return Settings()
