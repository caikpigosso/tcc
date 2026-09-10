"""Invariante do telefone do aluno: só entra em E.164 (SPEC-RF06).

O casamento entre o número que a Meta envia no webhook (só dígitos, sem ``+``) e
o número cadastrado depende de o banco guardar sempre a forma canônica. Quem
garante isso é o schema de cadastro — e este arquivo existe para que continue
garantindo: se alguém afrouxar o ``pattern``, ``variantes_telefone`` passa a não
encontrar o aluno e o webhook silenciosamente ignora as mensagens dele.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.api.schemas import PerfilPatch, RegistroIn

BASE = {
    "nome": "Aluna Teste",
    "email": "aluna@exemplo.com",
    "senha": "senha-bem-longa-123",
}


def _cadastrar(telefone: str) -> RegistroIn:
    return RegistroIn(**BASE, telefone_whatsapp=telefone)


def test_aceita_e164() -> None:
    assert _cadastrar("+5567999998888").telefone_whatsapp == "+5567999998888"


@pytest.mark.parametrize(
    "telefone",
    [
        "(67) 99999-8888",  # formato que o aluno digitaria naturalmente
        "67 99999-8888",
        "5567999998888",  # sem o '+': é o que a Meta manda, não o que se cadastra
        "+55 67 99999-8888",  # E.164 correto, mas com espaços
        "+55-67-99999-8888",
        "",
        "+0" + "1" * 10,  # E.164 não admite país começando em zero
        "+" + "9" * 20,  # acima do limite de 15 dígitos
    ],
)
def test_rejeita_formatos_nao_canonicos(telefone: str) -> None:
    """Qualquer grafia com pontuação ou sem '+' é recusada na entrada.

    É por isso que não existe normalização de telefone espalhada pelo código:
    o dado nunca chega ao banco fora do padrão.
    """
    with pytest.raises(ValidationError):
        _cadastrar(telefone)


def test_telefone_nao_e_alteravel_pelo_perfil() -> None:
    """O ``PATCH /me`` não expõe o telefone.

    Trocar o número exigiria revalidar a posse da linha no WhatsApp, então o
    campo fica de fora do perfil editável — e o cadastro segue como o único
    caminho de escrita, com a validação acima.
    """
    assert "telefone_whatsapp" not in PerfilPatch.model_fields
