from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.state import Resposta, TipoResposta
from app.db import Mensagem, Remetente, TipoConteudo


async def registrar_entrega(
    session: AsyncSession, resposta: Resposta, tipo: TipoResposta, whatsapp_message_id: str
) -> None:
    if not resposta.mensagem_id or not resposta.sessao_id or not whatsapp_message_id.strip():
        raise ValueError("Confirmação de entrega sem identificação da resposta ou do transporte.")
    session.add(
        Mensagem(
            id=resposta.mensagem_id,
            sessao_id=resposta.sessao_id,
            remetente=Remetente.AGENTE,
            tipo_conteudo=TipoConteudo(tipo),
            conteudo_texto=resposta.texto,
            idioma=resposta.idioma,
            agente_origem=resposta.agente_origem,
            whatsapp_message_id=whatsapp_message_id,
            enviada_em=datetime.now(timezone.utc),
        )
    )
    await session.commit()
