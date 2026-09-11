import json
from typing import Any

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agents.graph import construir_grafo
from app.agents.nodes.output import formatar_saida
from app.agents.nodes.responder import gerar_resposta
from app.agents.runner import ServicosTurno, processar_turno
from app.agents.state import estado_inicial
from app.config import Settings
from app.crypto import TokenCipher
from app.db import ConfiguracaoAPI, Mensagem, Remetente, TipoConteudo, Usuario
from app.llm.providers.deepseek_provider import DeepseekProvider
from app.llm.router import LLMRouter
from app.voice import ElevenLabsSTT, ElevenLabsTTS
from app.voice.preferences import PoliticaIdioma, PoliticasAgentes
from app.whatsapp.webhook import DependenciasWebhook, EventoMensagem, processar_evento
from tests import test_runner
from tests.conftest import LLMStub, config
from tests.test_runner import AGORA, ClienteFalso, ProvedorFalso
from tests.test_runtime_bilingue import configuracao

fabrica_sessao = test_runner.fabrica_sessao
session = test_runner.session
settings = test_runner.settings
usuario = test_runner.usuario


@pytest.mark.parametrize("sem_provedor", [False, True])
@pytest.mark.parametrize(
    ("politica", "idioma_esperado"),
    [(None, "pt-BR"), ("materno", "pt-BR"), ("alvo", "en"), ("bilingue", "pt-BR")],
)
async def test_falha_do_tutor_preserva_correcao_e_avisa_sem_nova_chamada(
    sem_provedor: bool, politica: PoliticaIdioma | None, idioma_esperado: str
) -> None:
    # Given: uma correção pronta e preferência por áudio, com o LLM indisponível.
    estado = estado_inicial(
        usuario_id="u",
        sessao_id="s",
        idioma_materno="pt-BR",
        idioma_alvo="en",
        mensagem_texto="I has a question",
        mensagem_era_audio=True,
        preferencia_audio=True,
    )
    estado["correcao_texto"] = "I have a question."
    estado["resposta_em_audio"] = True
    if politica is not None:
        estado["configuracao_voz"] = configuracao().model_copy(
            update={"agentes": PoliticasAgentes(tutor=politica)}
        )
    provedor = LLMStub(falhar=True)
    llm = LLMRouter(
        {"stub": provedor},
        {} if sem_provedor else {"stub": "chave-de-teste"},
        preferencia_rapido=["stub"],
        preferencia_forte=["stub"],
    )

    # When: o tutor e a saída processam a falha definitiva do provedor.
    estado.update(await gerar_resposta(estado, config(llm=llm)))
    respostas = (await formatar_saida(estado, config(llm=llm)))["respostas"]

    # Then: a correção antecede um aviso localizado, sem áudio nem nova completion.
    assert [(r.tipo, r.texto) for r in respostas[:1]] == [("correcao", "I have a question.")]
    assert len(respostas) == 2
    aviso = respostas[1]
    assert aviso.tipo == "texto"
    assert aviso.idioma == idioma_esperado
    assert aviso.agente_origem == "tutor"
    assert aviso.perfil_voz is None
    assert aviso.texto.strip()
    assert "chave-de-teste" not in aviso.texto
    assert "stub" not in aviso.texto
    assert estado["resposta_em_audio"] is False
    assert len(provedor.chamadas) == (0 if sem_provedor else 1)


@pytest.mark.parametrize("configurado", [False, True])
async def test_grafo_proativo_conclui_com_aviso_quando_tutor_falha(configurado: bool) -> None:
    # Given: uma sessão proativa de áudio e um provedor que falha.
    estado = estado_inicial(
        usuario_id="u",
        sessao_id="s",
        idioma_materno="pt-BR",
        idioma_alvo="en",
        modo="proativo",
        preferencia_audio=True,
        configuracao_voz=configuracao() if configurado else None,
    )
    llm = LLMStub(falhar=True)

    # When: o grafo real executa o turno completo.
    saida = await construir_grafo().ainvoke(estado, config(llm=llm))

    # Then: a saída contém um aviso escrito em vez de abortar a sessão.
    assert len(saida["respostas"]) == 1
    assert saida["respostas"][0].tipo == "texto"
    assert saida["respostas"][0].texto.strip()
    assert len(llm.chamadas) == 1


async def test_audio_com_avaliacao_vazia_avisa_persiste_e_nao_duplica(
    session: AsyncSession,
    usuario: Usuario,
    settings: Settings,
    fabrica_sessao: async_sessionmaker[AsyncSession],
) -> None:
    cadastro = await session.scalar(
        select(ConfiguracaoAPI).where(ConfiguracaoAPI.usuario_id == usuario.id)
    )
    assert cadastro is not None
    cadastro.token_deepseek_criptografado = TokenCipher(settings.master_key).encrypt(
        "deepseek-teste", usuario.id
    )
    await session.commit()
    pedidos: list[dict[str, Any]] = []

    def llm_vazio(pedido: httpx.Request) -> httpx.Response:
        pedidos.append(json.loads(pedido.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": ""}}]})

    def transcrever(pedido: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"text": "I have a question"})

    def tts_proibido(pedido: httpx.Request) -> httpx.Response:
        pytest.fail("O aviso de indisponibilidade não deve ser sintetizado.")

    cliente = ClienteFalso()
    deps = DependenciasWebhook(
        abrir_sessao=fabrica_sessao,
        cliente=cliente,
        stt=ElevenLabsSTT(transport=httpx.MockTransport(transcrever)),
        tts=ElevenLabsTTS(transport=httpx.MockTransport(tts_proibido)),
        servicos=ServicosTurno(
            grafo=construir_grafo(),
            provedores={"deepseek": DeepseekProvider(transport=httpx.MockTransport(llm_vazio))},
            settings=settings,
            agora=lambda: AGORA,
        ),
    )
    evento = EventoMensagem(
        usuario.telefone_whatsapp, "audio-avaliacao-vazia", "audio", media_id="midia-teste"
    )

    await processar_evento(evento, deps)

    assert len(cliente.textos) == 1
    assert "não consegui preparar" in cliente.textos[0][1]
    assert cliente.audios == []
    assert cliente.baixados == ["midia-teste"]
    assert len(pedidos) == 2
    assert pedidos[0]["messages"][-1]["content"] == "I have a question"
    assert "tem_erro" in pedidos[0]["messages"][0]["content"]
    async with fabrica_sessao() as consulta:
        mensagens = list((await consulta.scalars(select(Mensagem))).all())
        assert len(mensagens) == 2
        entrada = next(m for m in mensagens if m.remetente == Remetente.ALUNO)
        saida = next(m for m in mensagens if m.remetente == Remetente.AGENTE)
        assert entrada.tipo_conteudo == TipoConteudo.AUDIO
        assert entrada.conteudo_texto == "I have a question"
        assert entrada.url_audio == "whatsapp:midia-teste"
        assert saida.tipo_conteudo == TipoConteudo.TEXTO
        assert saida.conteudo_texto == cliente.textos[0][1]
        assert saida.whatsapp_message_id == "wamid.texto1"

    await processar_evento(evento, deps)
    assert len(cliente.textos) == 1
    assert len(pedidos) == 2
    async with fabrica_sessao() as consulta:
        assert len(list((await consulta.scalars(select(Mensagem))).all())) == 2


async def test_runner_nao_oculta_erro_de_programacao(
    session: AsyncSession, usuario: Usuario, settings: Settings
) -> None:
    class GrafoQuebrado:
        async def ainvoke(self, estado: Any, config: Any = None) -> Any:
            raise ValueError("defeito interno")

    with pytest.raises(ValueError, match="defeito interno"):
        await processar_turno(
            session,
            usuario,
            texto="I have a question",
            servicos=ServicosTurno(
                grafo=GrafoQuebrado(),
                provedores={"openai": ProvedorFalso()},
                settings=settings,
                agora=lambda: AGORA,
            ),
        )
