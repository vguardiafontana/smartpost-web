import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from app.core.state import StateDB
from app.delivery.gateway import profile_session
from app.delivery.whatsapp import send_one
from app.core.models import RunContext
from datetime import datetime


def test_unconfirmed_is_durable_and_cannot_be_resent(tmp_path, monkeypatch):
    import app.delivery.whatsapp as wa
    path = tmp_path / 'reporte.xlsx'
    path.write_bytes(b'ejemplo')
    run = RunContext('prueba', datetime(2026, 11, 29), tmp_path)
    state = StateDB(tmp_path / 'state.sqlite')
    page = MagicMock()
    outgoing = MagicMock()
    outgoing.count = AsyncMock(return_value=0)
    page.locator.return_value.filter.return_value = outgoing
    page.locator.return_value.get_by_text.return_value.count = AsyncMock(return_value=1)
    monkeypatch.setattr(wa, 'open_exact_group', AsyncMock())
    monkeypatch.setattr(wa, 'attach_document', AsyncMock())
    monkeypatch.setattr(wa, '_exact_title_matches', AsyncMock(return_value=[True]))
    monkeypatch.setattr(wa, 'click_send', AsyncMock(side_effect=RuntimeError('conexión interrumpida')))
    settings = {'performance': {'whatsapp': {}}}
    result = asyncio.run(send_one(page, path, 'SELLER', 'GRUPO', True, tmp_path, settings, state, run, message_template=''))
    assert result['status'] == 'unconfirmed'
    state.close()
    state = StateDB(tmp_path / 'state.sqlite')
    again = asyncio.run(send_one(page, path, 'SELLER', 'GRUPO', True, tmp_path, settings, state, run, message_template=''))
    assert again['status'] == 'unconfirmed'
    assert wa.click_send.await_count == 1
    state.close()


def test_profile_lock_rejects_concurrent_operation(tmp_path, monkeypatch):
    import app.delivery.gateway as gateway
    monkeypatch.setattr(gateway, 'resolve_path', lambda *args: tmp_path / 'perfil')
    gateway._profile_guard.acquire()
    try:
        async def try_open():
            async with profile_session({}):
                pass
        with pytest.raises(RuntimeError, match='ocupado'):
            asyncio.run(try_open())
    finally:
        gateway._profile_guard.release()
