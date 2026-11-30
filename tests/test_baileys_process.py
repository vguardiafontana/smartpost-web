import asyncio
from pathlib import Path

import pytest

from app.delivery.baileys_process import Bridge, BridgeError

NODE = Path("build/node-wa/node-v26.13.1-win-x64/node.exe")
pytestmark = pytest.mark.skipif(not NODE.is_file(), reason="Falta preparar el Node fijado del piloto")


def test_bridge_fake_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setenv("SMARTPOST_WA_TEST_ONLY", "1")

    async def workflow():
        bridge = Bridge(tmp_path / "auth", fake=True, executable=NODE.resolve())
        try:
            assert (await bridge.hello())["node_version"] == "26.13.1"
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
