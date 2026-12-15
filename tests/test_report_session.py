import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.descarga import session as mod
from app.descarga.epresis_api import EpresisAPI, SessionExpired


def test_one_report_session_reuses_browser_auth_and_export_api(tmp_path, monkeypatch):
    page = SimpleNamespace(url='https://example.test/home')
    context = SimpleNamespace(pages=[page], request=object(), close=AsyncMock())
    playwright = SimpleNamespace(chromium=SimpleNamespace(launch_persistent_context=AsyncMock(return_value=context)),
                                 stop=AsyncMock())
    start = AsyncMock(return_value=playwright)
    monkeypatch.setattr(mod, 'async_playwright', lambda: SimpleNamespace(start=start))
    auth = AsyncMock()
    navigate = AsyncMock(return_value='https://example.test/guides')
    monkeypatch.setattr(mod, 'ensure_authenticated', auth)
    monkeypatch.setattr(mod, 'navigate_to_guide_search', navigate)
    monkeypatch.setattr(mod, 'extract_csrf_token', AsyncMock(return_value='token'))
    cfg = {'epresis': {'base_url': 'https://example.test'}, 'paths': {'epresis_profile': str(tmp_path / 'profile')}}

    async def check():
        shared = mod.ReportSession(cfg, logging.getLogger('test'))
        async with mod.report_session(cfg, logging.getLogger('test'), False, shared) as one:
            client_api = await one.clients()
            first_api = await one.guides()
        async with mod.report_session(cfg, logging.getLogger('test'), False, shared) as two:
            assert await two.guides() is first_api
            assert await two.clients() is client_api
        assert auth.await_count == navigate.await_count == start.await_count == 1
        context.close.assert_not_awaited()
        assert first_api.csrf == 'token'
        await shared.close()
        await shared.close()
        context.close.assert_awaited_once()
        playwright.stop.assert_awaited_once()
        # A new attempt may reauthenticate after a session expiry.
        assert await shared.guides() is not first_api
        assert start.await_count == 2
        await shared.close()

    asyncio.run(check())


def test_shared_api_releases_successful_and_failed_responses():
    async def check():
        api = EpresisAPI(None, {'base_url': 'https://example.test'}, 'token', logging.getLogger('test'))
        ok = SimpleNamespace(status=200, ok=True, json=AsyncMock(return_value={'data': []}), dispose=AsyncMock())
        assert await api._json_response(ok, 'test') == {'data': []}
        ok.dispose.assert_awaited_once()
        expired = SimpleNamespace(status=419, dispose=AsyncMock())
        try:
            await api._json_response(expired, 'test')
        except SessionExpired:
            pass
        else:
            raise AssertionError('SessionExpired esperado')
        expired.dispose.assert_awaited_once()

    asyncio.run(check())
