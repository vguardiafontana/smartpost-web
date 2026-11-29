import asyncio
import logging
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.busqueda_guias import service


def test_linux_downloads_xls_and_matches_driver_by_dni(monkeypatch):
    data = (Path(__file__).parent / 'fixtures' / 'distribuidores_test.xls').read_bytes()
    response = SimpleNamespace(ok=True, body=AsyncMock(return_value=data))
    context = SimpleNamespace(request=SimpleNamespace(post=AsyncMock(return_value=response)))
    page = SimpleNamespace(goto=AsyncMock(), locator=lambda _: SimpleNamespace(count=AsyncMock(return_value=0)))
    monkeypatch.setattr(service, 'sys', SimpleNamespace(platform='linux'))
    result = asyncio.run(service._download_distributor_excel_index(
        page, context, {'base_url': 'https://ejemplo.invalid', 'request_timeout_ms': 1000}, logging.getLogger('test')))
    assert result['28401234']['phone'] == '1123456789'
    assert service._exact_registry_identity('28401234', result['28401234'])
