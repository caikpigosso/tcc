"""Canal alternativo do WhatsApp, pareado por QR Code (ADR-006).

A Meta Cloud API (``client.py``) exige conta comercial verificada e número
dedicado — barreiras que atrapalham demonstrar o sistema. Este módulo oferece o
mesmo contrato por cima do protocolo do WhatsApp Web, em que o número é pareado
lendo um QR Code, como se fosse mais um aparelho conectado.

**É um canal não oficial.** Vale o registro, porque a escolha tem consequência:
o protocolo é obtido por engenharia reversa, o uso contraria os termos do
WhatsApp e o número pode ser bloqueado sem aviso. Serve para desenvolvimento e
demonstração, com um chip separado — não para produção.

O que o resto do sistema enxerga não muda: :class:`ClienteQR` satisfaz o mesmo
``ClienteMensagens`` do cliente oficial, e as mensagens recebidas viram o mesmo
``EventoMensagem`` que o webhook produz, entregue ao mesmo ``processar_evento``.
Trocar de canal é trocar uma linha de configuração.

A biblioteca ``neonize`` é opcional (extra ``whatsapp-qr``): os imports ficam
dentro das funções para o backend subir normalmente sem ela.
"""

from __future__ import annotations

import asyncio
import logging
from collections import OrderedDict
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

from app.whatsapp.webhook import (
    DependenciasWebhook,
    EventoMensagem,
    processar_evento,
    variantes_telefone,
)

log = logging.getLogger(__name__)

#: Quantas mídias recentes ficam disponíveis para download.
#:
#: O contrato ``download_media(media_id)`` é da Meta, que serve mídia por id. No
#: WhatsApp Web o download precisa da mensagem inteira (traz as chaves de
#: descriptografia), então guardamos as últimas mensagens com mídia e usamos o id
#: como chave. Só o áudio que acabou de chegar é baixado, então um punhado basta.
_LIMITE_MIDIAS = 64

#: Instante em que o áudio é considerado grande demais para uma aula (2 min).
LIMITE_AUDIO_SEGUNDOS = 120

#: Quanto o encerramento espera pelos turnos ainda em andamento.
#:
#: Mesma ordem de grandeza do timeout de rede do cliente (``client._TIMEOUT``):
#: o que falta ao turno é terminar as chamadas de síntese e envio.
SEGUNDOS_DRENAGEM = 30.0


class TurnosEmVoo:
    """Conta os turnos sendo atendidos, para o encerramento não cortar um pela metade.

    Um turno responde em várias mensagens — a correção sai em texto, a resposta
    do tutor vem depois, às vezes em mais de um áudio — e cada uma só é gravada
    em ``mensagens`` depois que o transporte confirma o envio (SPEC-RF01 §6).
    Derrubar o canal no meio disso entrega ao aluno um pedaço da conversa, sem
    registro do resto: ele recebe o reparo de uma frase e nenhuma resposta ao
    que disse.

    O turno roda dentro do handler de evento da biblioteca, não em uma task
    nossa, então não há o que aguardar no encerramento — daí esta contagem.
    """

    def __init__(self) -> None:
        self._ativos = 0
        self._ocioso = asyncio.Event()
        self._ocioso.set()

    @property
    def ativos(self) -> int:
        """Quantos turnos estão sendo atendidos neste instante."""
        return self._ativos

    @asynccontextmanager
    async def acompanhar(self) -> AsyncIterator[None]:
        """Marca o turno como em andamento enquanto o bloco executa."""
        self._ativos += 1
        self._ocioso.clear()
        try:
            yield
        finally:
            self._ativos -= 1
            if self._ativos == 0:
                self._ocioso.set()

    async def aguardar(self, segundos: float | None = None) -> bool:
        """Espera os turnos terminarem; ``False`` se o tempo acabou antes.

        O limite existe para um turno travado (provedor que não responde) não
        impedir o encerramento da aplicação.
        """
        if self._ativos == 0:
            return True
        limite = SEGUNDOS_DRENAGEM if segundos is None else segundos
        try:
            await asyncio.wait_for(self._ocioso.wait(), limite)
        except asyncio.TimeoutError:
            return False
        return True


class WhatsAppQRError(Exception):
    """Falha no canal pareado por QR Code."""


class ClienteQR:
    """Envio pelo WhatsApp Web, com a mesma interface do cliente oficial."""

    def __init__(self, cliente: Any) -> None:
        self._cliente = cliente
        #: media_id -> mensagem original, para o download posterior.
        self._midias: OrderedDict[str, Any] = OrderedDict()
        #: telefone -> endereços conhecidos daquele contato, na ordem a tentar.
        #:
        #: O WhatsApp mantém dois endereços por contato (o número e o LID) e
        #: recusa um deles conforme a conversa foi estabelecida. A mensagem
        #: recebida revela os dois, então guardá-los evita consultar o servidor.
        self._enderecos: OrderedDict[str, list[Any]] = OrderedDict()

    # ------------------------------------------------------------- envio
    async def _enviar(self, telefone: str, acao: str, envio: Any) -> str:
        """Envia tentando os endereços possíveis do contato, na ordem útil.

        O WhatsApp aceita dois endereços por contato: o número
        (``…@s.whatsapp.net``) e o LID (``…@lid``), e **recusa um deles**
        dependendo de como aquela conversa foi estabelecida. Não há como saber
        de antemão qual serve — nem a mensagem recebida diz, porque ela pode
        chegar por um endereço e exigir o outro na resposta.

        Então tenta-se o mais provável, e a recusa é tratada como informação, não
        como falha: o outro endereço entra em seguida. O que funcionar fica
        guardado para as próximas mensagens daquele aluno.
        """
        digitos = _so_digitos(telefone)
        if not digitos:
            raise WhatsAppQRError(f"{acao}: telefone vazio.")

        ultimo: Exception | None = None
        async for jid in self._candidatos(digitos):
            try:
                resposta = await envio(jid)
            except Exception as exc:  # noqa: BLE001 — a lib levanta tipos variados
                ultimo = exc
                log.debug("%s falhou em %s@%s: %s", acao, jid.User, jid.Server, exc)
                continue
            self._promover(digitos, jid)  # este funcionou; tente-o primeiro
            return str(getattr(resposta, "ID", "") or "")

        raise WhatsAppQRError(f"{acao}: {ultimo}") from ultimo

    async def _candidatos(self, digitos: str) -> AsyncIterator[Any]:
        """Endereços a tentar, produzidos sob demanda e sem repetição.

        A consulta do LID só acontece se os anteriores falharem: quando o
        endereço já conhecido funciona — o caso comum, numa conversa em
        andamento — nenhuma ida ao servidor é paga.
        """
        from neonize.utils import build_jid

        vistos: set[tuple[str, str]] = set()

        def novo(jid: Any) -> bool:
            chave = (str(getattr(jid, "User", "")), str(getattr(jid, "Server", "")))
            if not chave[0] or chave in vistos:
                return False
            vistos.add(chave)
            return True

        for conhecido in self._enderecos.get(digitos, []):
            if novo(conhecido):
                yield conhecido

        # Todas as grafias do número, não só a cadastrada. Um celular brasileiro
        # existe com e sem o nono dígito, e o WhatsApp guarda o contato numa
        # forma só — enviar para a outra é recusado com "no LID found", como se
        # o contato não existisse. É a mesma normalização que o recebimento já
        # fazia para encontrar o aluno.
        for variante in _grafias(digitos):
            candidato = build_jid(variante)
            if novo(candidato):
                yield candidato

        for variante in _grafias(digitos):
            try:
                lid = await self._cliente.get_lid_from_pn(build_jid(variante))
            except Exception as exc:  # noqa: BLE001 — nem todo contato tem LID
                log.info("Sem LID para %s: %s", variante, exc)
                continue
            if lid is not None and novo(lid):
                yield lid

    def registrar_endereco(self, telefone: str, jids: Any) -> None:
        """Guarda os endereços conhecidos de um contato, na ordem de tentativa."""
        digitos = _so_digitos(telefone)
        if not digitos:
            return
        novos = jids if isinstance(jids, list) else [jids]
        validos = [j for j in novos if j is not None and str(getattr(j, "User", "") or "")]
        if not validos:
            return
        self._enderecos[digitos] = validos
        self._enderecos.move_to_end(digitos)
        while len(self._enderecos) > _LIMITE_MIDIAS:
            self._enderecos.popitem(last=False)

    def _promover(self, digitos: str, jid: Any) -> None:
        """Põe na frente o endereço que o servidor aceitou."""
        restantes = [
            j
            for j in self._enderecos.get(digitos, [])
            if (str(getattr(j, "User", "")), str(getattr(j, "Server", "")))
            != (str(getattr(jid, "User", "")), str(getattr(jid, "Server", "")))
        ]
        self._enderecos[digitos] = [jid, *restantes]
        self._enderecos.move_to_end(digitos)

    async def send_text(self, to: str, text: str) -> str:
        return await self._enviar(
            to, "Falha ao enviar texto", lambda jid: self._cliente.send_message(jid, text)
        )

    async def send_audio(self, to: str, audio: bytes, mime: str) -> str:
        """Envia como **nota de voz** (``ptt``), não como arquivo anexado.

        É o formato que o tutor deve ter numa conversa: bolha com forma de onda,
        tocável direto. Combina com o OGG/Opus que a síntese já devolve.
        """
        mensagem = await self._cliente.build_audio_message(audio, ptt=True)
        # A detecção da biblioteca omite codecs=opus, necessário no cliente móvel.
        mensagem.audioMessage.mimetype = mime
        return await self._enviar(
            to, "Falha ao enviar áudio", lambda jid: self._cliente.send_message(jid, mensagem)
        )

    # ---------------------------------------------------------- download
    async def download_media(self, media_id: str) -> tuple[bytes, str]:
        mensagem = self._midias.get(media_id)
        if mensagem is None:
            raise WhatsAppQRError(
                f"Mídia {media_id} não está mais disponível para download; "
                "só as mais recentes ficam em memória."
            )
        try:
            dados = await self._cliente.download_any(mensagem)
        except Exception as exc:  # noqa: BLE001
            raise WhatsAppQRError(f"Falha ao baixar mídia: {exc}") from exc
        audio = getattr(mensagem, "audioMessage", None)
        mime = str(getattr(audio, "mimetype", "") or "audio/ogg; codecs=opus")
        return bytes(dados), mime

    def registrar_midia(self, media_id: str, mensagem: Any) -> None:
        """Guarda a mensagem para um download posterior, descartando as antigas."""
        self._midias[media_id] = mensagem
        self._midias.move_to_end(media_id)
        while len(self._midias) > _LIMITE_MIDIAS:
            self._midias.popitem(last=False)


def _grafias(digitos: str) -> list[str]:
    """Grafias do número a tentar, começando pela cadastrada.

    Um celular brasileiro existe com e sem o nono dígito, e o WhatsApp guarda o
    contato numa forma só — enviar para a outra é recusado como se o número não
    existisse. A cadastrada vem primeiro porque é a correta na maioria das
    contas; as demais são a rede de segurança.
    """
    vistos = {digitos}
    ordenadas = [digitos]
    for variante in variantes_telefone(digitos):
        so_digitos = _so_digitos(variante)
        if so_digitos and so_digitos not in vistos:
            vistos.add(so_digitos)
            ordenadas.append(so_digitos)
    return ordenadas


def _so_digitos(numero: str) -> str:
    """``+55 67 9…`` -> ``55679…`` (o formato que o ``build_jid`` espera)."""
    return "".join(c for c in numero if c.isdigit())


#: Servidor de um JID que representa um número de telefone de verdade.
SERVIDOR_TELEFONE = "s.whatsapp.net"

#: Servidor de um JID que representa um **LID** (identificador opaco). O WhatsApp
#: passou a endereçar conversas assim para não expor o número, então o ``User``
#: de um JID desses é um identificador interno — não serve para achar o aluno.
SERVIDOR_LID = "lid"


def _numero_do_jid(jid: Any) -> str:
    """Número de telefone de um JID, ou vazio se ele for um LID."""
    if jid is None:
        return ""
    if str(getattr(jid, "Server", "") or "") != SERVIDOR_TELEFONE:
        return ""
    return str(getattr(jid, "User", "") or "")


def telefone_do_remetente(fonte: Any) -> str:
    """Descobre o telefone de quem enviou, mesmo quando o JID é um LID.

    O WhatsApp endereça parte das conversas por LID (``…@lid``) em vez do
    número. Nesses casos o ``Sender``/``Chat`` trazem um identificador opaco, e
    o número real vem no campo alternativo (``SenderAlt``) — é assim que o
    protocolo mantém os dois endereços em paralelo.

    Sem isto, uma conversa endereçada por LID nunca encontra o aluno: a busca
    procura o identificador como se fosse telefone, não acha, e a mensagem é
    ignorada em silêncio.
    """
    for campo in ("SenderAlt", "Sender", "Chat"):
        numero = _numero_do_jid(getattr(fonte, campo, None))
        if numero:
            return numero
    return ""


def enderecos_de_origem(fonte: Any) -> list[Any]:
    """Todos os endereços que a mensagem recebida revela sobre o contato.

    O protocolo carrega os dois endereços em paralelo: quando a conversa é
    endereçada pelo número, o campo alternativo traz o LID; quando é endereçada
    por LID, traz o número. Guardar os dois evita depender de uma consulta ao
    servidor para descobrir por onde a resposta é aceita.
    """
    achados: list[Any] = []
    for campo in ("Chat", "Sender", "SenderAlt"):
        jid = getattr(fonte, campo, None)
        if jid is not None and str(getattr(jid, "User", "") or ""):
            achados.append(jid)
    return achados


def evento_de_mensagem(ev: Any) -> tuple[EventoMensagem | None, Any]:
    """Traduz um evento da biblioteca no ``EventoMensagem`` que o sistema usa.

    Devolve ``(evento, mensagem_com_midia)``. A segunda posição só vem
    preenchida para áudio, e é o que :meth:`ClienteQR.registrar_midia` guarda.

    Ignora o que não interessa a uma aula: mensagens enviadas pelo próprio
    número, conversas de grupo e tipos que o tutor não trata.
    """
    info = getattr(ev, "Info", None)
    fonte = getattr(info, "MessageSource", None)
    if fonte is None or getattr(fonte, "IsFromMe", False):
        return None, None
    if getattr(fonte, "IsGroup", False):
        return None, None

    remetente = telefone_do_remetente(fonte)
    identificador = str(getattr(info, "ID", "") or "")
    if not remetente or not identificador:
        # Sem telefone não há como achar o aluno. Acontece quando a conversa é
        # endereçada só por LID e o protocolo não mandou o número junto.
        if not remetente:
            log.info("Mensagem sem telefone identificável (endereçada por LID); ignorada.")
        return None, None

    msg = getattr(ev, "Message", None)
    if msg is None:
        return None, None

    texto = str(getattr(msg, "conversation", "") or "")
    if not texto:
        estendida = getattr(msg, "extendedTextMessage", None)
        texto = str(getattr(estendida, "text", "") or "")
    if texto:
        return EventoMensagem(remetente, identificador, "texto", texto=texto), None

    audio = getattr(msg, "audioMessage", None)
    if audio is not None and getattr(audio, "URL", None):
        if getattr(audio, "seconds", 0) > LIMITE_AUDIO_SEGUNDOS:
            return EventoMensagem(remetente, identificador, "outro"), None
        return (
            EventoMensagem(remetente, identificador, "audio", media_id=identificador),
            msg,
        )

    return EventoMensagem(remetente, identificador, "outro"), None


async def escutar(
    deps_de: Callable[[ClienteQR], DependenciasWebhook],
    *,
    nome_sessao: str = "ailang",
    banco: str | None = None,
    ao_mostrar_qr: Callable[[bytes], None] | None = None,
    ao_conectar: Callable[[ClienteQR], None] | None = None,
    ao_desconectar: Callable[[], None] | None = None,
    turnos: TurnosEmVoo | None = None,
) -> None:
    """Conecta pelo QR Code e atende as mensagens até ser cancelado.

    ``deps_de`` monta as dependências a partir do cliente já conectado — é o
    mesmo objeto que o webhook usa, então o turno segue exatamente o mesmo
    caminho (busca do aluno, transcrição, grafo, envio).

    A sessão fica gravada em SQLite: o QR só é pedido no primeiro pareamento, e
    reinícios seguintes reconectam sozinhos.

    ``turnos`` deixa quem encerra a aplicação esperar os turnos em andamento
    antes de derrubar o canal; sem ele a contagem é interna e ninguém observa.
    """
    turnos = turnos if turnos is not None else TurnosEmVoo()
    try:
        from neonize.aioze.client import NewAClient
        from neonize.aioze.events import ConnectedEv, DisconnectedEv, LoggedOutEv, MessageEv
    except ImportError as exc:  # pragma: no cover - depende do extra instalado
        raise WhatsAppQRError(
            "O canal por QR Code precisa do extra 'whatsapp-qr'. "
            'Instale com: pip install -e "backend[whatsapp-qr]" '
            "(no macOS, também 'brew install libmagic')."
        ) from exc

    # No cliente assíncrono o primeiro argumento **é** o arquivo da sessão — não
    # existe parâmetro `database` (esse é do cliente síncrono).
    cliente_lib = NewAClient(banco or nome_sessao)
    cliente = ClienteQR(cliente_lib)

    if ao_mostrar_qr is not None:

        @cliente_lib.event.qr  # type: ignore[untyped-decorator]
        async def _qr(_: Any, dados: bytes) -> None:
            ao_mostrar_qr(dados)

    @cliente_lib.event(ConnectedEv)  # type: ignore[untyped-decorator]
    async def _conectado(_: Any, __: Any) -> None:
        log.info("Canal do WhatsApp conectado (pareado por QR Code).")
        if ao_conectar is not None:
            ao_conectar(cliente)

    async def _desconectado(_: NewAClient, __: DisconnectedEv | LoggedOutEv) -> None:
        if ao_desconectar is not None:
            ao_desconectar()

    cliente_lib.event(DisconnectedEv)(_desconectado)
    cliente_lib.event(LoggedOutEv)(_desconectado)

    @cliente_lib.event(MessageEv)  # type: ignore[untyped-decorator]
    async def _mensagem(_: Any, ev: Any) -> None:
        evento, com_midia = evento_de_mensagem(ev)
        if evento is None:
            return
        origens = enderecos_de_origem(getattr(getattr(ev, "Info", None), "MessageSource", None))
        cliente.registrar_endereco(evento.telefone, origens)
        if com_midia is not None:
            cliente.registrar_midia(evento.media_id or evento.whatsapp_message_id, com_midia)
        # Mesmo ponto de entrada do webhook: escopo de correlação, busca do
        # aluno pelo telefone e tratamento de erro já vêm de lá.
        async with turnos.acompanhar():
            await processar_evento(evento, deps_de(cliente))

    await cliente_lib.connect()
    try:
        await cliente_lib.idle()
    except asyncio.CancelledError:  # pragma: no cover - encerramento da aplicação
        log.info("Canal do WhatsApp encerrado.")
        raise


def imprimir_qr(dados: bytes) -> None:
    """Desenha o QR Code no terminal para o pareamento inicial."""
    try:
        import segno
    except ImportError:  # pragma: no cover
        log.warning("Instale 'segno' para ver o QR Code no terminal.")
        return
    print("\nAbra o WhatsApp > Aparelhos conectados > Conectar aparelho:\n")  # noqa: T201
    segno.make_qr(dados).terminal(compact=True)
