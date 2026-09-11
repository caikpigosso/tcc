"""Canal do WhatsApp pareado por QR Code (ADR-006).

Nada aqui conecta ao WhatsApp: o cliente da biblioteca é um dublê. O que se
testa é a nossa parte — traduzir o evento da biblioteca no ``EventoMensagem``
que o sistema já sabe processar, e cumprir o mesmo contrato de envio do cliente
oficial, para os dois canais serem intercambiáveis.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.whatsapp.client import ClienteMensagens
from app.whatsapp.qr_client import (
    LIMITE_AUDIO_SEGUNDOS,
    SERVIDOR_LID,
    SERVIDOR_TELEFONE,
    ClienteQR,
    WhatsAppQRError,
    _so_digitos,
    enderecos_de_origem,
    evento_de_mensagem,
    telefone_do_remetente,
)

TELEFONE = "5567988887777"


# --------------------------------------------------------------------- dublês
class ClienteLibFalso:
    """Substitui o cliente da biblioteca: registra o que seria enviado."""

    def __init__(
        self,
        *,
        erro: Exception | None = None,
        dados: bytes = b"audio",
        lid: Any = None,
        erro_lid: Exception | None = None,
    ) -> None:
        self.textos: list[tuple[str, str]] = []
        self.audios: list[tuple[str, bytes, bool]] = []
        self.mimes_audio: list[str] = []
        self.baixados: list[Any] = []
        self.destinos: list[Any] = []
        self.consultas_lid: list[Any] = []
        self._erro = erro
        self._dados = dados
        self._lid = lid
        self._erro_lid = erro_lid

    async def get_lid_from_pn(self, jid: Any) -> Any:
        self.consultas_lid.append(jid)
        if self._erro_lid is not None:
            raise self._erro_lid
        return self._lid

    #: Servidores que este dublê recusa, imitando o "no LID found" do servidor.
    recusa: tuple[str, ...] = ()

    async def send_message(self, jid: Any, texto: str | SimpleNamespace) -> Any:
        if self._erro is not None:
            raise self._erro
        self.destinos.append(jid)
        if str(getattr(jid, "Server", "")) in self.recusa:
            raise RuntimeError(f"no LID found for {jid.User}@{jid.Server} from server")
        if isinstance(texto, SimpleNamespace):
            self.audios.append((str(jid.User), texto.dados, texto.audioMessage.PTT))
            self.mimes_audio.append(texto.audioMessage.mimetype)
            return SimpleNamespace(ID="wamid.audio")
        self.textos.append((str(jid.User), texto))
        return SimpleNamespace(ID="wamid.enviado")

    async def send_audio(self, jid: Any, audio: bytes, ptt: bool = False) -> Any:
        mensagem = await self.build_audio_message(audio, ptt=ptt)
        return await self.send_message(jid, mensagem)

    async def build_audio_message(self, audio: bytes, ptt: bool = False) -> SimpleNamespace:
        if self._erro is not None:
            raise self._erro
        return SimpleNamespace(
            dados=audio, audioMessage=SimpleNamespace(PTT=ptt, mimetype="audio/ogg")
        )

    async def download_any(self, mensagem: Any) -> bytes:
        if self._erro is not None:
            raise self._erro
        self.baixados.append(mensagem)
        return self._dados


def _evento(
    *,
    texto: str = "",
    audio_segundos: int | None = None,
    de_mim: bool = False,
    grupo: bool = False,
    identificador: str = "wamid.1",
    remetente: str = TELEFONE,
) -> Any:
    """Monta um evento com a forma que a biblioteca entrega."""
    msg: Any = SimpleNamespace(conversation=texto, extendedTextMessage=None, audioMessage=None)
    if audio_segundos is not None:
        msg.audioMessage = SimpleNamespace(
            URL="https://mmg.whatsapp.net/x",
            seconds=audio_segundos,
            mimetype="audio/ogg; codecs=opus",
        )
    telefone = SimpleNamespace(User=remetente, Server=SERVIDOR_TELEFONE)
    fonte = SimpleNamespace(
        IsFromMe=de_mim, IsGroup=grupo, Chat=telefone, Sender=telefone, SenderAlt=None
    )
    return SimpleNamespace(Info=SimpleNamespace(ID=identificador, MessageSource=fonte), Message=msg)


# ------------------------------------------------------------- tradução
def test_mensagem_de_texto_vira_evento() -> None:
    evento, midia = evento_de_mensagem(_evento(texto="I has eat lunch"))

    assert evento is not None
    assert evento.tipo == "texto"
    assert evento.texto == "I has eat lunch"
    assert evento.telefone == TELEFONE
    assert evento.whatsapp_message_id == "wamid.1"
    assert midia is None


def test_texto_citado_tambem_e_lido() -> None:
    """Responder a uma mensagem troca ``conversation`` por ``extendedTextMessage``."""
    ev = _evento()
    ev.Message.extendedTextMessage = SimpleNamespace(text="and you?")

    evento, _ = evento_de_mensagem(ev)

    assert evento is not None
    assert evento.tipo == "texto"
    assert evento.texto == "and you?"


def test_audio_vira_evento_com_midia_para_baixar() -> None:
    evento, midia = evento_de_mensagem(_evento(audio_segundos=8))

    assert evento is not None
    assert evento.tipo == "audio"
    assert evento.media_id == "wamid.1"
    # A mensagem inteira volta: é dela que sai o download no WhatsApp Web.
    assert midia is not None


def test_audio_longo_demais_nao_vira_aula() -> None:
    """Um áudio de vários minutos não é prática de conversa — e custa caro no STT."""
    evento, midia = evento_de_mensagem(_evento(audio_segundos=LIMITE_AUDIO_SEGUNDOS + 1))

    assert evento is not None
    assert evento.tipo == "outro"
    assert midia is None


@pytest.mark.parametrize(
    ("kwargs", "motivo"),
    [
        ({"de_mim": True, "texto": "oi"}, "mensagem enviada pelo próprio tutor"),
        ({"grupo": True, "texto": "oi"}, "conversa de grupo"),
        ({"identificador": "", "texto": "oi"}, "evento sem identificador"),
        ({"remetente": "", "texto": "oi"}, "evento sem remetente"),
    ],
)
def test_eventos_ignorados(kwargs: dict[str, Any], motivo: str) -> None:
    """O tutor atende conversa individual do aluno; o resto passa batido."""
    evento, _ = evento_de_mensagem(_evento(**kwargs))

    assert evento is None, motivo


def test_tipo_nao_suportado_vira_outro() -> None:
    """Figurinha, imagem e afins chegam como ``outro`` e o webhook já responde."""
    evento, _ = evento_de_mensagem(_evento())

    assert evento is not None
    assert evento.tipo == "outro"


# ----------------------------------------------------------------- envio
async def test_envia_texto_para_o_numero_certo() -> None:
    lib = ClienteLibFalso()
    cliente = ClienteQR(lib)

    identificador = await cliente.send_text("+55 67 98888-7777", "Nice! And you?")

    assert lib.textos == [(TELEFONE, "Nice! And you?")]
    assert identificador == "wamid.enviado"


async def test_audio_sai_como_nota_de_voz() -> None:
    """``ptt`` é o que diferencia a bolha de voz de um arquivo anexado."""
    lib = ClienteLibFalso()
    cliente = ClienteQR(lib)

    await cliente.send_audio(f"+{TELEFONE}", b"OggS-opus", "audio/ogg; codecs=opus")

    destino, audio, ptt = lib.audios[0]
    assert (destino, audio) == (TELEFONE, b"OggS-opus")
    assert ptt is True


@pytest.mark.parametrize("mime", ["audio/ogg; codecs=opus", "audio/mpeg"])
async def test_audio_preserva_mime_do_provedor_na_mensagem(mime: str) -> None:
    lib = ClienteLibFalso()
    cliente = ClienteQR(lib)

    identificador = await cliente.send_audio(TELEFONE, b"audio", mime)

    assert lib.mimes_audio == [mime]
    assert identificador == "wamid.audio"


async def test_falha_de_envio_vira_erro_do_canal() -> None:
    cliente = ClienteQR(ClienteLibFalso(erro=RuntimeError("conexão caiu")))

    with pytest.raises(WhatsAppQRError):
        await cliente.send_text(TELEFONE, "oi")


# -------------------------------------------------------------- download
async def test_baixa_audio_registrado() -> None:
    lib = ClienteLibFalso(dados=b"conteudo-do-audio")
    cliente = ClienteQR(lib)
    ev = _evento(audio_segundos=5)
    evento, midia = evento_de_mensagem(ev)
    assert evento is not None
    cliente.registrar_midia(evento.media_id or "", midia)

    dados, mime = await cliente.download_media(evento.media_id or "")

    assert dados == b"conteudo-do-audio"
    assert mime == "audio/ogg; codecs=opus"


async def test_midia_desconhecida_falha_com_mensagem_util() -> None:
    cliente = ClienteQR(ClienteLibFalso())

    with pytest.raises(WhatsAppQRError, match="não está mais disponível"):
        await cliente.download_media("wamid.que-nunca-chegou")


def test_cache_de_midias_nao_cresce_sem_limite() -> None:
    """Guardar toda mídia da conversa vazaria memória num processo longo."""
    cliente = ClienteQR(ClienteLibFalso())

    for i in range(200):
        cliente.registrar_midia(f"wamid.{i}", SimpleNamespace(indice=i))

    assert len(cliente._midias) <= 64
    assert "wamid.199" in cliente._midias  # a mais recente fica
    assert "wamid.0" not in cliente._midias  # a mais antiga sai


# ------------------------------------------------------------- contrato
def test_cliente_qr_satisfaz_o_mesmo_contrato_do_oficial() -> None:
    """É isto que permite trocar de canal mexendo só na configuração."""
    assert isinstance(ClienteQR(ClienteLibFalso()), ClienteMensagens)


@pytest.mark.parametrize(
    ("entrada", "esperado"),
    [
        ("+5567988887777", "5567988887777"),
        ("+55 67 98888-7777", "5567988887777"),
        ("(67) 98888-7777", "67988887777"),
    ],
)
def test_numero_vira_digitos(entrada: str, esperado: str) -> None:
    assert _so_digitos(entrada) == esperado


# ------------------------------------------------------------------- LID
def _jid(user: str, servidor: str) -> Any:
    return SimpleNamespace(User=user, Server=servidor)


def test_telefone_sai_do_jid_comum() -> None:
    fonte = SimpleNamespace(
        Chat=_jid(TELEFONE, SERVIDOR_TELEFONE),
        Sender=_jid(TELEFONE, SERVIDOR_TELEFONE),
        SenderAlt=None,
    )

    assert telefone_do_remetente(fonte) == TELEFONE


def test_telefone_sai_do_campo_alternativo_quando_o_jid_e_lid() -> None:
    """O caso real: o WhatsApp endereça por LID e manda o número em ``SenderAlt``.

    Sem tratar isto, o identificador do LID era usado como se fosse telefone, a
    busca não encontrava o aluno e a mensagem era descartada em silêncio.
    """
    fonte = SimpleNamespace(
        Chat=_jid("95288194760927", SERVIDOR_LID),
        Sender=_jid("95288194760927", SERVIDOR_LID),
        SenderAlt=_jid(TELEFONE, SERVIDOR_TELEFONE),
    )

    assert telefone_do_remetente(fonte) == TELEFONE


def test_lid_sem_numero_nenhum_nao_vira_telefone() -> None:
    """Melhor ignorar do que sair procurando o aluno por um identificador opaco."""
    lid = _jid("95288194760927", SERVIDOR_LID)
    fonte = SimpleNamespace(Chat=lid, Sender=lid, SenderAlt=None)

    assert telefone_do_remetente(fonte) == ""


def test_mensagem_endereçada_por_lid_encontra_o_aluno() -> None:
    """Ponta a ponta da tradução: LID no chat, número no campo alternativo."""
    ev = _evento(texto="hello")
    lid = _jid("95288194760927", SERVIDOR_LID)
    ev.Info.MessageSource.Chat = lid
    ev.Info.MessageSource.Sender = lid
    ev.Info.MessageSource.SenderAlt = _jid(TELEFONE, SERVIDOR_TELEFONE)

    evento, _ = evento_de_mensagem(ev)

    assert evento is not None
    assert evento.telefone == TELEFONE


def test_mensagem_so_com_lid_e_ignorada() -> None:
    ev = _evento(texto="hello")
    lid = _jid("95288194760927", SERVIDOR_LID)
    ev.Info.MessageSource.Chat = lid
    ev.Info.MessageSource.Sender = lid
    ev.Info.MessageSource.SenderAlt = None

    evento, _ = evento_de_mensagem(ev)

    assert evento is None


# ------------------------------------------------- destinatário e LID
async def test_responde_no_endereco_de_onde_a_mensagem_veio() -> None:
    """Reusar o endereço da conversa evita consultar o servidor a cada resposta."""
    lib = ClienteLibFalso()
    cliente = ClienteQR(lib)
    origem = _jid("95288194760927", SERVIDOR_LID)
    cliente.registrar_endereco(TELEFONE, origem)

    await cliente.send_text(f"+{TELEFONE}", "oi")

    assert lib.destinos[0] is origem
    assert lib.consultas_lid == []  # não precisou perguntar ao servidor


async def test_nao_consulta_o_lid_quando_o_numero_funciona() -> None:
    """A consulta só acontece se for preciso — ida ao servidor custa tempo."""
    lib = ClienteLibFalso(lid=_jid("95288194760927", SERVIDOR_LID))
    cliente = ClienteQR(lib)

    await cliente.send_text(f"+{TELEFONE}", "oi")

    assert lib.textos == [(TELEFONE, "oi")]
    assert lib.consultas_lid == [], "o número bastou; não havia o que consultar"


async def test_lid_consultado_uma_vez_fica_guardado() -> None:
    """Depois que o LID resolve o envio, ele vira a primeira tentativa."""
    lib = ClienteLibFalso(lid=_jid("95288194760927", SERVIDOR_LID))
    lib.recusa = (SERVIDOR_TELEFONE,)  # força a consulta na primeira mensagem
    cliente = ClienteQR(lib)

    await cliente.send_text(TELEFONE, "primeira")
    await cliente.send_text(TELEFONE, "segunda")

    assert len(lib.consultas_lid) == 1, "a segunda deveria usar o endereço guardado"


async def test_sem_lid_no_servidor_envia_pelo_numero() -> None:
    """Contato comum continua funcionando: nem todo mundo é endereçado por LID."""
    lib = ClienteLibFalso(erro_lid=RuntimeError("no LID found"))
    cliente = ClienteQR(lib)

    await cliente.send_text(TELEFONE, "oi")

    assert lib.destinos[0].User == TELEFONE
    assert lib.destinos[0].Server == SERVIDOR_TELEFONE


async def test_audio_tambem_usa_o_endereco_resolvido() -> None:
    lib = ClienteLibFalso()
    cliente = ClienteQR(lib)
    origem = _jid("95288194760927", SERVIDOR_LID)
    cliente.registrar_endereco(TELEFONE, origem)

    await cliente.send_audio(TELEFONE, b"OggS", "audio/ogg; codecs=opus")

    assert lib.audios[0][0] == "95288194760927"


# ----------------------------------------- recusa de endereço pelo servidor
async def test_recusa_no_numero_faz_tentar_o_lid() -> None:
    """O servidor recusa um dos endereços do contato; o outro precisa ser tentado.

    Era o que faltava: a resposta era gerada e persistida, mas nunca chegava ao
    aluno porque a recusa do primeiro endereço encerrava o envio.
    """
    lid = _jid("95288194760927", SERVIDOR_LID)
    lib = ClienteLibFalso(lid=lid)
    lib.recusa = (SERVIDOR_TELEFONE,)  # o número é recusado, como no caso real
    cliente = ClienteQR(lib)

    identificador = await cliente.send_text(f"+{TELEFONE}", "Hey! How are you?")

    assert identificador == "wamid.enviado"
    assert lib.textos == [("95288194760927", "Hey! How are you?")]


async def test_endereco_guardado_recusado_nao_impede_o_envio() -> None:
    """O endereço da conversa recebida pode não servir para responder."""
    lid = _jid("95288194760927", SERVIDOR_LID)
    lib = ClienteLibFalso(lid=lid)
    lib.recusa = (SERVIDOR_TELEFONE,)
    cliente = ClienteQR(lib)
    # a mensagem chegou pelo número, mas a resposta por ele será recusada
    cliente.registrar_endereco(TELEFONE, _jid(TELEFONE, SERVIDOR_TELEFONE))

    await cliente.send_text(TELEFONE, "oi")

    assert lib.textos[-1][0] == "95288194760927"


async def test_endereco_que_funcionou_e_reaproveitado() -> None:
    lid = _jid("95288194760927", SERVIDOR_LID)
    lib = ClienteLibFalso(lid=lid)
    lib.recusa = (SERVIDOR_TELEFONE,)
    cliente = ClienteQR(lib)

    await cliente.send_text(TELEFONE, "primeira")
    tentativas_ate_agora = len(lib.destinos)
    await cliente.send_text(TELEFONE, "segunda")

    # a segunda acerta de primeira, sem repetir o endereço recusado
    assert len(lib.destinos) == tentativas_ate_agora + 1
    assert lib.destinos[-1] is lid


async def test_todos_os_enderecos_recusados_falha_com_o_motivo() -> None:
    lib = ClienteLibFalso(erro_lid=RuntimeError("sem lid"))
    lib.recusa = (SERVIDOR_TELEFONE, SERVIDOR_LID)
    cliente = ClienteQR(lib)

    with pytest.raises(WhatsAppQRError, match="no LID found"):
        await cliente.send_text(TELEFONE, "oi")


# ------------------------------- endereços que a mensagem revela
def test_mensagem_revela_numero_e_lid() -> None:
    """O protocolo carrega os dois endereços; guardar ambos evita ir ao servidor.

    Era o que faltava: quando a conversa chega pelo número, o LID vem no campo
    alternativo — e é justamente ele que o servidor exige na resposta.
    """
    numero = _jid(TELEFONE, SERVIDOR_TELEFONE)
    lid = _jid("95288194760927", SERVIDOR_LID)
    fonte = SimpleNamespace(Chat=numero, Sender=numero, SenderAlt=lid)

    achados = enderecos_de_origem(fonte)

    assert lid in achados, "o LID precisa entrar na lista de tentativas"
    assert numero in achados


async def test_lid_visto_na_mensagem_e_usado_sem_consultar_o_servidor() -> None:
    lib = ClienteLibFalso(erro_lid=RuntimeError("no LID found"))
    lib.recusa = (SERVIDOR_TELEFONE,)  # o servidor recusa o número, como no caso real
    cliente = ClienteQR(lib)
    lid = _jid("95288194760927", SERVIDOR_LID)
    cliente.registrar_endereco(TELEFONE, [_jid(TELEFONE, SERVIDOR_TELEFONE), lid])

    await cliente.send_text(TELEFONE, "Hey there!")

    assert lib.textos == [("95288194760927", "Hey there!")]
    assert lib.consultas_lid == [], "o LID já veio na mensagem; nada a consultar"


async def test_endereco_aceito_vai_para_a_frente_da_fila() -> None:
    lib = ClienteLibFalso(erro_lid=RuntimeError("sem lid"))
    lib.recusa = (SERVIDOR_TELEFONE,)
    cliente = ClienteQR(lib)
    lid = _jid("95288194760927", SERVIDOR_LID)
    cliente.registrar_endereco(TELEFONE, [_jid(TELEFONE, SERVIDOR_TELEFONE), lid])

    await cliente.send_text(TELEFONE, "primeira")
    tentativas = len(lib.destinos)
    await cliente.send_text(TELEFONE, "segunda")

    assert len(lib.destinos) == tentativas + 1, "a segunda não repete o recusado"
    assert lib.destinos[-1] is lid


# --------------------------------------------------- nono dígito brasileiro
async def test_envia_para_a_grafia_sem_o_nono_digito() -> None:
    """O WhatsApp guarda o contato numa grafia só; a outra é recusada.

    Este era o caso real: o cadastro tinha 13 dígitos (+55 67 9 9826-8327), o
    WhatsApp conhecia o contato com 12 (55 67 9826-8327), e o envio falhava com
    "no LID found" — como se o número não existisse.
    """
    lib = ClienteLibFalso(erro_lid=RuntimeError("sem lid"))
    cliente = ClienteQR(lib)
    # o dublê aceita só a grafia sem o nono dígito, como o servidor real fazia
    original = lib.send_message

    async def so_sem_nono(jid, texto):  # noqa: ANN001, ANN202
        if jid.User == "5567998268327":
            lib.destinos.append(jid)
            raise RuntimeError(f"no LID found for {jid.User}@{jid.Server} from server")
        return await original(jid, texto)

    lib.send_message = so_sem_nono  # type: ignore[method-assign]

    await cliente.send_text("+5567998268327", "Hi again!")

    assert lib.textos == [("556798268327", "Hi again!")]


async def test_grafia_que_funcionou_e_reaproveitada() -> None:
    lib = ClienteLibFalso(erro_lid=RuntimeError("sem lid"))
    cliente = ClienteQR(lib)
    original = lib.send_message

    async def so_sem_nono(jid, texto):  # noqa: ANN001, ANN202
        if jid.User == "5567998268327":
            lib.destinos.append(jid)
            raise RuntimeError("no LID found")
        return await original(jid, texto)

    lib.send_message = so_sem_nono  # type: ignore[method-assign]

    await cliente.send_text("+5567998268327", "primeira")
    tentativas = len(lib.destinos)
    await cliente.send_text("+5567998268327", "segunda")

    assert len(lib.destinos) == tentativas + 1, "a segunda não repete a grafia recusada"
    assert lib.destinos[-1].User == "556798268327"
