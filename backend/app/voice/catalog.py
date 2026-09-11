from typing import Final

from pydantic import BaseModel, ConfigDict

from app.voice.preferences import ConfiguracaoVozInvalida, PerfilVoz, ProvedorVoz


class IdiomaVoz(BaseModel):
    model_config = ConfigDict(frozen=True)
    codigo: str
    nome: str


class ModeloVoz(BaseModel):
    model_config = ConfigDict(frozen=True)
    id: str
    nome: str
    idiomas: tuple[str, ...]
    recursos: tuple[str, ...] = ()


class ProvedorCatalogo(BaseModel):
    model_config = ConfigDict(frozen=True)
    id: ProvedorVoz
    nome: str
    modelos: tuple[ModeloVoz, ...]


class CatalogoVoz(BaseModel):
    model_config = ConfigDict(frozen=True)
    provedores: tuple[ProvedorCatalogo, ...]
    idiomas: tuple[IdiomaVoz, ...]


IDIOMAS: Final = (
    IdiomaVoz(codigo="pt-BR", nome="Português (Brasil)"),
    IdiomaVoz(codigo="en", nome="Inglês"),
    IdiomaVoz(codigo="es", nome="Espanhol"),
    IdiomaVoz(codigo="fr", nome="Francês"),
    IdiomaVoz(codigo="de", nome="Alemão"),
    IdiomaVoz(codigo="it", nome="Italiano"),
    IdiomaVoz(codigo="ja", nome="Japonês"),
    IdiomaVoz(codigo="ko", nome="Coreano"),
    IdiomaVoz(codigo="zh", nome="Chinês"),
)
CODIGOS_IDIOMA: Final = tuple(idioma.codigo for idioma in IDIOMAS)
CATALOGO: Final = CatalogoVoz(
    idiomas=IDIOMAS,
    provedores=(
        ProvedorCatalogo(
            id="fishaudio",
            nome="Fish Audio",
            modelos=(
                ModeloVoz(id="s2.1-pro", nome="S2.1 Pro", idiomas=CODIGOS_IDIOMA),
                ModeloVoz(id="s2.1-pro-free", nome="S2.1 Pro Free", idiomas=CODIGOS_IDIOMA),
                ModeloVoz(id="s2-pro", nome="S2 Pro", idiomas=CODIGOS_IDIOMA),
            ),
        ),
        ProvedorCatalogo(
            id="elevenlabs",
            nome="ElevenLabs",
            modelos=(
                ModeloVoz(id="eleven_flash_v2_5", nome="Flash v2.5", idiomas=CODIGOS_IDIOMA),
                ModeloVoz(
                    id="eleven_multilingual_v2", nome="Multilingual v2", idiomas=CODIGOS_IDIOMA
                ),
                ModeloVoz(id="eleven_v3", nome="Eleven v3", idiomas=CODIGOS_IDIOMA),
            ),
        ),
    ),
)


def validar_perfil(perfil: PerfilVoz) -> None:
    for provedor in CATALOGO.provedores:
        for modelo in provedor.modelos:
            if (provedor.id, modelo.id) == (perfil.provedor, perfil.modelo):
                if perfil.idioma in modelo.idiomas:
                    return
                raise ConfiguracaoVozInvalida("O modelo não atende ao idioma selecionado.")
    raise ConfiguracaoVozInvalida("Escolha um modelo do catálogo do provedor selecionado.")
