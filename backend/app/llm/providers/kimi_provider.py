"""Adaptador da API Kimi, da Moonshot AI (RNF02).

A plataforma publica um endpoint compatível com o ``/chat/completions`` da
OpenAI — mesmo corpo, mesmos campos de ``usage``, mesmo ``response_format`` para
JSON. O adaptador só reaproveita :class:`ChatCompletionsProvider` trocando nome,
endereço e modelos.

O endereço é configurável (``KIMI_BASE_URL``) porque a Moonshot mantém domínios
separados por região, e a conta do aluno só funciona no domínio onde foi criada.
"""

from __future__ import annotations

from typing import Final

from app.llm.providers.openai_provider import ChatCompletionsProvider

#: Domínio internacional. A plataforma também atende em ``api.moonshot.cn``, e a
#: chave criada num não vale no outro.
BASE_KIMI: Final = "https://api.moonshot.ai/v1"

#: Perfil -> modelo. Vem da configuração (``KIMI_MODELO_RAPIDO`` / ``_FORTE``):
#: os identificadores mudam a cada geração, e a plataforma recomenda consultar
#: ``GET /models`` para saber o que a conta tem disponível.
MODELOS_KIMI: Final[dict[str, str]] = {}


class KimiProvider(ChatCompletionsProvider):
    """Adaptador de chat completion para kimi."""

    nome: str = "kimi"
    base_url: str = BASE_KIMI
    modelos: dict[str, str] = MODELOS_KIMI
