import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.mensajes_choferes import distribuidores


def test_busca_en_padron_si_epresis_devuelve_500(monkeypatch, tmp_path):
    page = SimpleNamespace(goto=AsyncMock(return_value=SimpleNamespace(status=200)))
    context = SimpleNamespace(pages=[page], close=AsyncMock(),
        request=SimpleNamespace(post=AsyncMock(return_value=SimpleNamespace(ok=False, status=500))))
    playwright = SimpleNamespace(chromium=SimpleNamespace(launch_persistent_context=AsyncMock(return_value=context)))

    class PlaywrightContext:
        async def __aenter__(self): return playwright
        async def __aexit__(self, *_): pass

    monkeypatch.setattr(distribuidores, 'async_playwright', lambda: PlaywrightContext())
    monkeypatch.setattr(distribuidores, 'epresis_settings', lambda cfg: {'base_url': 'https://example.invalid', 'request_timeout_ms': 5000})
    monkeypatch.setattr(distribuidores, 'resolve_path', lambda cfg, key: tmp_path)
    monkeypatch.setattr(distribuidores, 'ensure_authenticated', AsyncMock())
    monkeypatch.setattr(distribuidores, 'extract_csrf_token', AsyncMock(return_value='token'))
    monkeypatch.setattr(distribuidores, '_download_distributor_excel_index', AsyncMock(return_value={
        '30123456': {'name': 'Persona Ejemplo', 'phone': '011 15 2345 6789'},
        '30888888': {'name': 'Otra Persona', 'phone': ''},
    }))
    rows = asyncio.run(distribuidores.buscar_distribuidores({}, 'Persona Ejemplo'))
    assert len(rows) == 1
    assert rows[0]['dni'] == '30123456'
    assert rows[0]['phone']
    context.close.assert_awaited_once()
    for suffix in ('P', 'A'):
        rows = asyncio.run(distribuidores.buscar_distribuidores({}, '30123456' + suffix))
        assert rows[0]['dni'] == '30123456'
        assert rows[0]['phone'] == '011 15 2345 6789'
