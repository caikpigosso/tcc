import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from unittest.mock import AsyncMock, Mock

import anyio
import pytest
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy.ext.asyncio import AsyncSession

from app import main
from app.config import Settings
from app.scheduler import AvisoMaterial, DependenciasDisparo, DependenciasMaterial
from app.whatsapp import DependenciasWebhook
from app.whatsapp.qr_client import ClienteQR, TurnosEmVoo


@dataclass
class CanalTeste:
    scheduler: AsyncIOScheduler
    qr: AsyncMock
    meta: AsyncMock
    banco: Mock
    disparar: AsyncMock
    avisar: AsyncMock
    iniciado: anyio.Event = field(default_factory=anyio.Event)
    encerrar: anyio.Event = field(default_factory=anyio.Event)
    encerrado: anyio.Event = field(default_factory=anyio.Event)
    conectar: Callable[[ClienteQR], None] = lambda cliente: None
    desconectar: Callable[[], None] = lambda: None
    turnos: TurnosEmVoo = field(default_factory=TurnosEmVoo)


@pytest.fixture
def canal(monkeypatch: pytest.MonkeyPatch) -> CanalTeste:
    scheduler = AsyncIOScheduler()
    monkeypatch.setattr(scheduler, "start", Mock())
    monkeypatch.setattr(scheduler, "shutdown", Mock())
    monkeypatch.setattr("apscheduler.schedulers.asyncio.AsyncIOScheduler", lambda: scheduler)
    qr = AsyncMock(spec=ClienteQR)
    meta = AsyncMock(spec=ClienteQR)
    banco = Mock(return_value=AsyncMock(spec=AsyncSession))
    monkeypatch.setattr("app.db.SessionLocal", banco)
    monkeypatch.setattr("app.whatsapp.client.WhatsAppClient", lambda settings: meta)
    monkeypatch.setattr("app.scheduler.jobs.WhatsAppClient", lambda settings: meta)

    async def disparar(session: AsyncSession, *, deps: DependenciasDisparo | None = None) -> int:
        deps = deps or DependenciasDisparo()
        await deps.obter_cliente().send_text("destino-teste", "sessao-teste")
        return 1

    async def avisar(session: AsyncSession, *, deps: DependenciasMaterial) -> int:
        assert deps.avisar is not None
        await deps.avisar(AvisoMaterial("aluno", "destino-teste", "url", "erro", "aviso-teste"))
        return 1

    ambiente = CanalTeste(
        scheduler, qr, meta, banco, AsyncMock(side_effect=disparar), AsyncMock(side_effect=avisar)
    )
    monkeypatch.setattr("app.scheduler.disparar_sessoes_pendentes", ambiente.disparar)
    monkeypatch.setattr("app.scheduler.avisar_materiais_com_erro", ambiente.avisar)

    async def escutar(
        deps_de: Callable[[ClienteQR], DependenciasWebhook],
        *,
        nome_sessao: str,
        banco: str | None,
        ao_mostrar_qr: Callable[[bytes], None],
        ao_conectar: Callable[[ClienteQR], None] | None = None,
        ao_desconectar: Callable[[], None] | None = None,
        turnos: TurnosEmVoo | None = None,
    ) -> None:
        assert turnos is not None, "o canal precisa expor os turnos em voo ao encerramento"
        ambiente.turnos = turnos
        ambiente.conectar = ao_conectar or ambiente.conectar
        ambiente.desconectar = ao_desconectar or ambiente.desconectar
        ambiente.iniciado.set()
        await ambiente.encerrar.wait()
        ambiente.encerrado.set()

    monkeypatch.setattr("app.whatsapp.qr_client.escutar", escutar)
    return ambiente


@asynccontextmanager
async def executar(
    canal: CanalTeste, monkeypatch: pytest.MonkeyPatch, modo: str = "qr"
) -> AsyncIterator[None]:
    settings = Settings(_env_file=None, WHATSAPP_MODO=modo, EMBEDDING_PROVIDER="openai")
    monkeypatch.setattr(main, "get_settings", lambda: settings)
    async with main.lifespan(main.app):
        if settings.usa_qr:
            with anyio.fail_after(2):
                await canal.iniciado.wait()
        yield


@pytest.mark.parametrize("job", ["sessoes", "avisos_materiais"])
async def test_job_qr_aguarda_conexao_sem_reservar(
    canal: CanalTeste, monkeypatch: pytest.MonkeyPatch, job: str
) -> None:
    async with executar(canal, monkeypatch):
        await canal.scheduler.get_job(job).func()
    canal.banco.assert_not_called()
    canal.meta.send_text.assert_not_awaited()


@pytest.mark.parametrize(
    "job,texto", [("sessoes", "sessao-teste"), ("avisos_materiais", "aviso-teste")]
)
async def test_job_usa_cliente_qr_conectado(
    canal: CanalTeste, monkeypatch: pytest.MonkeyPatch, job: str, texto: str
) -> None:
    async with executar(canal, monkeypatch):
        canal.conectar(canal.qr)
        await canal.scheduler.get_job(job).func()
    canal.qr.send_text.assert_awaited_once_with("destino-teste", texto)
    canal.meta.send_text.assert_not_awaited()


@pytest.mark.parametrize("job", ["sessoes", "avisos_materiais"])
async def test_job_qr_desconectado_preserva_fila(
    canal: CanalTeste, monkeypatch: pytest.MonkeyPatch, job: str
) -> None:
    async with executar(canal, monkeypatch):
        canal.conectar(canal.qr)
        canal.desconectar()
        await canal.scheduler.get_job(job).func()
    canal.banco.assert_not_called()
    canal.qr.send_text.assert_not_awaited()
    canal.meta.send_text.assert_not_awaited()


async def test_job_qr_encerrado_nao_usa_cliente_antigo(
    canal: CanalTeste, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with executar(canal, monkeypatch):
        canal.conectar(canal.qr)
        canal.encerrar.set()
        with anyio.fail_after(2):
            await canal.encerrado.wait()
        await canal.scheduler.get_job("sessoes").func()
    canal.banco.assert_not_called()
    canal.qr.send_text.assert_not_awaited()


@pytest.mark.parametrize(
    "job,texto", [("sessoes", "sessao-teste"), ("avisos_materiais", "aviso-teste")]
)
async def test_job_meta_preserva_canal_oficial(
    canal: CanalTeste, monkeypatch: pytest.MonkeyPatch, job: str, texto: str
) -> None:
    async with executar(canal, monkeypatch, "meta"):
        await canal.scheduler.get_job(job).func()
    canal.meta.send_text.assert_awaited_once_with("destino-teste", texto)
    canal.qr.send_text.assert_not_awaited()


async def test_encerramento_espera_o_turno_em_voo(
    canal: CanalTeste, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SPEC-RF01 §16 / T01.29: o aluno não pode ficar com metade da conversa.

    Um turno responde em várias mensagens e só grava cada uma após o transporte
    confirmar. Derrubar o canal no meio entrega a correção e engole a resposta
    do tutor — foi o que um reload em desenvolvimento provocou.
    """
    concluiu = False

    async def turno() -> None:
        nonlocal concluiu
        async with canal.turnos.acompanhar():
            await anyio.sleep(0.05)
            concluiu = True

    async with executar(canal, monkeypatch):
        tarefa = asyncio.create_task(turno())
        await anyio.sleep(0)
        assert canal.turnos.ativos == 1

    assert concluiu is True, "o encerramento cancelou o canal com o turno em andamento"
    await tarefa


async def test_encerramento_nao_fica_preso_em_turno_travado(
    canal: CanalTeste, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T01.30: a espera tem limite; um turno travado não segura o encerramento."""
    monkeypatch.setattr("app.whatsapp.qr_client.SEGUNDOS_DRENAGEM", 0.01)
    liberar = anyio.Event()

    async def turno() -> None:
        async with canal.turnos.acompanhar():
            await liberar.wait()

    with anyio.fail_after(2):
        async with executar(canal, monkeypatch):
            tarefa = asyncio.create_task(turno())
            await anyio.sleep(0)
            assert canal.turnos.ativos == 1

    liberar.set()
    await tarefa
