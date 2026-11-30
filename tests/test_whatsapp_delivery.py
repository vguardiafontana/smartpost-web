import asyncio
from datetime import datetime
from unittest.mock import AsyncMock

import pytest

from app.core.models import RunContext
from app.core.state import StateDB
from app.delivery.baileys_engine import WhatsAppError
from app.delivery.documents import enviar_documento
from app.delivery.gateway import operacion, esperar_turno
from app.delivery.types import DestinoResuelto, Resultado


class Engine:
    name = "baileys"

    def __init__(self, status="sent"):
        self.status = status
        self.calls = []

    async def resolver_destino(self, destination):
        return DestinoResuelto("grupo", "123@g.us", destination.valor, "cuenta", self.name)

    async def enviar_archivo(self, destination, path, *, nombre, mime, texto, id_envio, antes_de_enviar):
        antes_de_enviar()
        self.calls.append((destination, path.read_bytes(), nombre, mime, texto))
        return Resultado(self.status, id_envio, "wa-id")


def test_unconfirmed_document_blocks_retry_even_when_group_title_changes(tmp_path, monkeypatch):
    monkeypatch.setenv("SMARTPOST_DATA_DIR", str(tmp_path))
    pdf = tmp_path / "test.pdf"
    pdf.write_bytes(b"%PDF-test")
    run = RunContext("test", datetime(2026, 11, 29), tmp_path)
    engine = Engine("unconfirmed")
    db = StateDB(tmp_path / "ledger.sqlite")

    async def deliver(wa, group):
        return await enviar_documento(wa, pdf, "PRUEBA", group, "visitas", True, tmp_path, {}, db, run, "")

    async def workflow():
        async with operacion({}, engine=engine, motor="baileys") as wa:
            assert (await deliver(wa, "Grupo original"))["status"] == "unconfirmed"
            db.close()
    asyncio.run(workflow())
    db = StateDB(tmp_path / "ledger.sqlite")

    async def retry():
        async with operacion({}, engine=engine, motor="baileys") as wa:
            assert (await deliver(wa, "Grupo nuevo"))["status"] == "unconfirmed"
    asyncio.run(retry())
    assert len(engine.calls) == 1
    assert engine.calls[0][-1] == ""
    assert db.pending_file_attempts()[0]["referencia"] == "wa-id"
    db.close()


def test_operation_lock_and_pilot_gate(tmp_path, monkeypatch):
    monkeypatch.setenv("SMARTPOST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SMARTPOST_WA_PILOT", "1")
    engine = Engine()

    async def workflow():
        async with operacion({}, engine=engine, motor="baileys") as wa:
            with pytest.raises(WhatsAppError, match="ocupado"):
                async with operacion({}, motor="baileys"):
                    pass
            with pytest.raises(WhatsAppError, match="Probar WhatsApp"):
                await wa.enviar_texto(None, "prueba", id_envio="1", antes_de_enviar=lambda: pytest.fail())
            with pytest.raises(WhatsAppError, match="archivar"):
                await wa.archivar_desarchivar(modo="auto", logger=None)
    asyncio.run(workflow())


def test_rate_limiter_combines_interval_and_rolling_minute(monkeypatch):
    import time

    monkeypatch.setattr(time, "time", lambda: 100)
    sleep = AsyncMock()
    monkeypatch.setattr(asyncio, "sleep", sleep)
    state = type("State", (), {"dispatch_times": lambda _, since: list(range(55, 100, 3))})()
    asyncio.run(esperar_turno({}, state))
    sleep.assert_awaited_once_with(15)


def test_wall_clock_jump_does_not_skip_local_interval(tmp_path, monkeypatch):
    import time
    from app.delivery.gateway import recordar_despacho

    state = StateDB(tmp_path / "clock.db")
    try:
        recordar_despacho(state)
        monkeypatch.setattr(time, "time", lambda: 10**10)
        sleep = AsyncMock()
        monkeypatch.setattr(asyncio, "sleep", sleep)
        asyncio.run(esperar_turno({}, state))
        assert 2 < sleep.await_args.args[0] <= 3
    finally:
        state.close()
