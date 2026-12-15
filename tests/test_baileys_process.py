import asyncio
import pytest

from app.delivery.baileys_process import Bridge, BridgeError
from app.core.runtime_paths import NODE_VERSION, playwright_node_path

NODE = playwright_node_path()
pytestmark = pytest.mark.skipif(not NODE.is_file(), reason="Falta preparar el Node fijado del piloto")


def test_bridge_fake_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setenv("SMARTPOST_WA_TEST_ONLY", "1")

    async def workflow():
        bridge = Bridge(tmp_path / "auth", fake=True, executable=NODE.resolve())
        try:
            assert (await bridge.hello())["node_version"] == NODE_VERSION
            assert (await bridge.call("session.status"))["estado"] == "sin_vincular"
            assert (await bridge.call("session.link", {"attempt_id": "prueba"}))["estado"] == "vinculado"
            dest = await bridge.call("destination.resolve", {"tipo": "propio", "valor": "", "rol": None})
            result = await bridge.call("text.send", {"id_opaco": dest["id_opaco"], "id_envio": "test", "texto": "fake"})
            assert result["estado"] == "sent"
        finally:
            bridge.close()
        assert bridge.process.returncode == 0
        assert not (tmp_path / "auth").exists()

    asyncio.run(workflow())


def test_offline_flag_rejects_live_mode(tmp_path, monkeypatch):
    monkeypatch.setenv("SMARTPOST_WA_TEST_ONLY", "1")

    async def workflow():
        bridge = Bridge(tmp_path / "auth", executable=NODE.resolve())
        try:
            with pytest.raises(BridgeError, match="BAD_REQUEST"):
                await bridge.hello()
        finally:
            bridge.close()
        assert not (tmp_path / "auth").exists()

    asyncio.run(workflow())


def test_consecutive_sends_from_separate_workers_keep_the_same_session(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from unittest.mock import AsyncMock
    import uuid
    from app.core.state import StateDB
    from app.delivery.baileys_engine import BaileysEngine, cerrar_puente
    from app.delivery import gateway
    from app.mensajes_choferes.service import send_batch

    monkeypatch.setenv('SMARTPOST_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('SMARTPOST_WA_TEST_ONLY', '1')
    monkeypatch.setattr(gateway, 'esperar_turno', AsyncMock())
    cfg = {'paths': {'whatsapp_baileys_profile': str(tmp_path / 'profile')}, 'whatsapp': {'engine': 'baileys'}}
    cerrar_puente()
    try:
        engine = BaileysEngine(cfg, executable=NODE.resolve())
        assert asyncio.run(engine.vincular()).estado == 'vinculado'
        def worker():
            state = StateDB(tmp_path / 'state.sqlite')
            events = []
            try:
                draft = {'id': uuid.uuid4().hex, 'chofer': 'Prueba', 'telefono': '+5491123456789',
                         'guias': [], 'texto': 'Mensaje simulado', 'filas': []}
                asyncio.run(send_batch(cfg, [draft], 'cuenta', state, lambda _, result: events.append(result['status'])))
                return events
            finally:
                state.close()
        with ThreadPoolExecutor(max_workers=2) as pool:
            assert pool.submit(worker).result() == ['sent']
            assert pool.submit(worker).result() == ['sent']
            assert pool.submit(worker).result() == ['sent']
    finally:
        cerrar_puente()


def test_bridge_releases_session_lock_even_if_closed_pipe_fails():
    import threading
    from types import SimpleNamespace
    from unittest.mock import Mock
    broken = SimpleNamespace(close=Mock(side_effect=BrokenPipeError('conexión cerrada')))
    bridge = Bridge.__new__(Bridge)
    bridge._close_lock = threading.Lock(); bridge._closed = False
    bridge.process = SimpleNamespace(poll=lambda: 0, stdin=broken, stdout=broken)
    bridge._reader = SimpleNamespace(join=Mock())
    bridge._lease = SimpleNamespace(__exit__=Mock())
    bridge.close(); bridge.close()
    bridge._lease.__exit__.assert_called_once_with(None, None, None)
