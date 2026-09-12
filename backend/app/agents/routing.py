"""Destino ativo da conversa e transferência entre agentes (ADR-010).

O aluno fala com vários professores pelo mesmo WhatsApp, então alguma coisa
precisa decidir a quem cada mensagem pertence. Essa decisão é **durável e
determinística**: fica em ``roteamento_conversas``, nasce de um pedido explícito
do aluno (:mod:`app.agents.routing_selection`) e nunca da simples presença de um
idioma no texto — no meio da aula o aluno fala sobre idiomas o tempo todo.

Um pedido de troca é comando de roteamento, não aula: o grafo de ensino não roda
nele e o corretor não o avalia como tentativa no idioma alvo. Quem responde é o
roteador, no idioma materno do aluno.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.identity import garantir_identidades
from app.agents.routing_selection import Destino, selecionar
from app.db import AgenteEstudo, RoteamentoConversa, TipoAgente, Usuario

CANAL_PADRAO = "whatsapp"

_CONFIRMACAO = {
    "pt": "Pronto! Agora você está falando com {nome}. Pode começar.",
    "en": "Done! You are now talking to {nome}. Go ahead.",
    "es": "¡Listo! Ahora estás hablando con {nome}. Puedes empezar.",
}
_AMBIGUIDADE = {
    "pt": "Você tem mais de um professor para isso: {nomes}. Com qual deles quer falar?",
    "en": "You have more than one teacher for that: {nomes}. Which one do you want?",
    "es": "Tienes más de un profesor para eso: {nomes}. ¿Con cuál quieres hablar?",
}


@dataclass(frozen=True)
class Encaminhamento:
    """A quem este turno pertence, e se houve transferência."""

    agente: AgenteEstudo
    trocou: bool = False
    #: Preenchido só quando o pedido serve a mais de um professor.
    candidatos: tuple[AgenteEstudo, ...] = field(default=())

    @property
    def ambiguo(self) -> bool:
        return bool(self.candidatos)

    @property
    def do_roteador(self) -> bool:
        """O turno é do roteador — confirmação ou pergunta —, não da aula."""
        return self.trocou or self.ambiguo


def _texto(tabela: dict[str, str], idioma_materno: str, **campos: str) -> str:
    modelo = tabela.get(idioma_materno.split("-", 1)[0].lower(), tabela["en"])
    return modelo.format(**campos)


def confirmacao(agente: AgenteEstudo, idioma_materno: str) -> str:
    return _texto(_CONFIRMACAO, idioma_materno, nome=agente.nome)


def esclarecimento(candidatos: tuple[AgenteEstudo, ...], idioma_materno: str) -> str:
    return _texto(_AMBIGUIDADE, idioma_materno, nomes=", ".join(a.nome for a in candidatos))


async def agentes_de_estudo(session: AsyncSession, usuario_id: str) -> list[AgenteEstudo]:
    """Professores ativos do aluno, do mais antigo para o mais novo."""
    stmt = (
        select(AgenteEstudo)
        .where(
            AgenteEstudo.usuario_id == usuario_id,
            AgenteEstudo.tipo == TipoAgente.ESTUDO,
            AgenteEstudo.ativo.is_(True),
        )
        .order_by(AgenteEstudo.criado_em, AgenteEstudo.id)
    )
    return list((await session.scalars(stmt)).all())


async def roteador_de(session: AsyncSession, usuario: Usuario) -> AgenteEstudo:
    """Identidade do roteador; cria as identidades padrão se ainda faltarem."""
    await garantir_identidades(session, usuario)
    agente = await session.scalar(
        select(AgenteEstudo).where(
            AgenteEstudo.usuario_id == usuario.id,
            AgenteEstudo.tipo == TipoAgente.ROTEADOR,
        )
    )
    assert agente is not None  # garantir_identidades acabou de assegurá-la
    return agente


async def destino_atual(
    session: AsyncSession, usuario: Usuario, *, canal: str = CANAL_PADRAO
) -> AgenteEstudo:
    """Professor que está com a conversa; o legado quando ninguém foi escolhido.

    Um destino apontando para agente removido ou arquivado não prende a conversa:
    a conta volta ao professor legado em vez de ficar sem ninguém.
    """
    rota = await session.get(RoteamentoConversa, (usuario.id, canal))
    if rota is not None and rota.agente_ativo_id is not None:
        agente = await session.get(AgenteEstudo, rota.agente_ativo_id)
        if agente is not None and agente.ativo and agente.usuario_id == usuario.id:
            return agente
    return await garantir_identidades(session, usuario)


async def fixar_destino(
    session: AsyncSession, usuario_id: str, agente_id: str, *, canal: str = CANAL_PADRAO
) -> None:
    """Grava o novo destino e avança a versão.

    A versão serve ao envio: uma saída preparada antes da troca não pode sair
    como se fosse do professor novo.
    """
    rota = await session.get(RoteamentoConversa, (usuario_id, canal))
    if rota is None:
        rota = RoteamentoConversa(usuario_id=usuario_id, canal=canal, versao=0)
        session.add(rota)
    rota.agente_ativo_id = agente_id
    rota.versao += 1
    await session.flush()


async def encaminhar(
    session: AsyncSession, usuario: Usuario, texto: str, *, canal: str = CANAL_PADRAO
) -> Encaminhamento:
    """Decide o dono deste turno a partir do pedido atual do aluno."""
    atual = await destino_atual(session, usuario, canal=canal)
    agentes = await agentes_de_estudo(session, usuario.id)
    escolha = selecionar(texto, [Destino(a.id, a.nome, a.identificador, a.idioma) for a in agentes])
    if escolha is None:
        return Encaminhamento(agente=atual)

    escolhidos = tuple(a for a in agentes if a.id in set(escolha))
    if len(escolhidos) > 1:
        return Encaminhamento(agente=atual, candidatos=escolhidos)
    if not escolhidos or escolhidos[0].id == atual.id:
        # Pedir o professor com quem já se está falando não é uma transferência.
        return Encaminhamento(agente=atual)
    return Encaminhamento(agente=escolhidos[0], trocou=True)
