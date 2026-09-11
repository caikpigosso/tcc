from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

PapelIdioma = Literal["materno", "alvo"]
AgenteVoz = Literal["tutor", "apoio", "correcao"]
PoliticaIdioma = Literal["materno", "alvo", "bilingue"]
ProvedorVoz = Literal["fishaudio", "elevenlabs"]
IdentificadorVoz = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")]


class ConfiguracaoVozInvalida(ValueError):
    pass


class PerfilVoz(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True, str_strip_whitespace=True)

    provedor: ProvedorVoz
    modelo: Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.-]+$")]
    voice_id: IdentificadorVoz
    idioma: Annotated[str, Field(min_length=2, max_length=10)]


class PoliticasAgentes(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    tutor: PoliticaIdioma = "bilingue"
    apoio: PoliticaIdioma = "materno"
    correcao: PoliticaIdioma = "materno"


class ConfiguracaoVoz(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    ativo: bool = False
    materno: PerfilVoz | None = None
    alvo: PerfilVoz | None = None
    agentes: PoliticasAgentes = Field(default_factory=PoliticasAgentes)

    @model_validator(mode="after")
    def conferir_ativacao(self) -> ConfiguracaoVoz:
        if self.ativo and (self.materno is None or self.alvo is None):
            raise ConfiguracaoVozInvalida(
                "Configure as duas vozes antes de ativar o modo bilíngue."
            )
        return self
