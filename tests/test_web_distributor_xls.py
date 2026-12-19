import asyncio
import logging
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.busqueda_guias import service


def test_downloads_xls_and_matches_driver_by_dni_without_excel():
    data = (Path(__file__).parent / 'fixtures' / 'distribuidores_test.xls').read_bytes()
    response = SimpleNamespace(ok=True, body=AsyncMock(return_value=data))
    context = SimpleNamespace(request=SimpleNamespace(post=AsyncMock(return_value=response)))
    page = SimpleNamespace(goto=AsyncMock(), locator=lambda _: SimpleNamespace(count=AsyncMock(return_value=0)))
    result = asyncio.run(service._download_distributor_excel_index(
        page, context, {'base_url': 'https://ejemplo.invalid', 'request_timeout_ms': 1000}, logging.getLogger('test')))
    assert result['28401234']['phone'] == '1123456789'
    assert service._exact_registry_identity('28401234', result['28401234'])



def test_recovers_epresis_workbook_with_repeated_sector(monkeypatch):
    import xlrd
    from xlrd.compdoc import CompDocError
    data = (Path(__file__).parent / 'fixtures' / 'distribuidores_test.xls').read_bytes()
    read = xlrd.open_workbook

    def repeated_sector(**kwargs):
        if not kwargs.get('ignore_workbook_corruption'):
            raise CompDocError('Workbook corruption: seen[2] == 4')
        return read(**kwargs)

    monkeypatch.setattr(xlrd, 'open_workbook', repeated_sector)
    result = service._read_distributor_xls_bytes(data, logging.getLogger('test'))
    assert result['28401234']['phone'] == '1123456789'


def test_grid_queries_data_endpoint_and_stops_on_valid_document():
    driver = {'dni': '30123456P', 'celular': '1123456789'}
    response = SimpleNamespace(ok=True, json=AsyncMock(return_value={'total': 1, 'rows': [driver]}))
    post = AsyncMock(return_value=response)
    context = SimpleNamespace(request=SimpleNamespace(post=post))
    settings = {'base_url': 'https://example.invalid', 'distributor_search_path': '/distribuidores/lista-distribuidores'}
    rows = asyncio.run(service._related_distributor_rows(context, settings, 'test', '30123456',
                                                        'Persona Prueba', logging.getLogger('test')))
    assert rows == [driver]
    assert post.await_count == 1
    assert post.await_args.args[0] == 'https://example.invalid/distribuidores/distribuidoresListJSON'
