"""Adaptador da família GLM, da Z.ai / Zhipu (RNF02).

A plataforma publica um endpoint compatível com o ``/chat/completions`` da
OpenAI, então o adaptador só reaproveita :class:`ChatCompletionsProvider`
trocando nome, endereço e modelos.

O endereço **precisa** ser configurável (``GLM_BASE_URL``) porque a Z.ai separa
o endpoint conforme o tipo de conta:

- ``https://api.z.ai/api/paas/v4`` — cobrança por token;
- ``https://api.z.ai/api/coding/paas/v4`` — cota da assinatura mensal;
- ``https://open.bigmodel.cn/api/paas/v4`` — plataforma chinesa.

Apontar para o endereço errado não dá erro de autenticação: a chave é aceita e o
consumo simplesmente não sai da cota que o aluno pagou.
"""

from __future__ import annotations

from typing import Final

from app.llm.providers.openai_provider import ChatCompletionsProvider

#: Endpoint de cobrança por token, na plataforma internacional.
BASE_GLM: Final = "https://api.z.ai/api/paas/v4"

#: Perfil -> modelo. Vem da configuração (``GLM_MODELO_RAPIDO`` / ``_FORTE``):
#: os identificadores mudam a cada geração e variam conforme o plano da conta.
MODELOS_GLM: Final[dict[str, str]] = {}


class GlmProvider(ChatCompletionsProvider):
    """Adaptador de chat completion para glm."""

    nome: str = "glm"
    base_url: str = BASE_GLM
    modelos: dict[str, str] = MODELOS_GLM
