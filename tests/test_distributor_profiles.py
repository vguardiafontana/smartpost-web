import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.busqueda_guias.distributor_profiles import related_phones
from app.busqueda_guias.service import DistributorIndex, _related_distributor_rows


def test_both_directions_of_profile_suffix_without_document():
    entries = [{'name': 'Rosa Paulina PRAM', 'dni': '', 'phone': '1123456789'}]
    assert related_phones('', 'Rosa Paulina', entries)[0]['numero'] == '1123456789'
    entries[0]['name'] = 'Rosa Paulina'
    assert related_phones('', 'Rosa Paulina PRAM', entries)[0]['numero'] == '1123456789'


def test_document_is_prioritized_and_conflicting_documents_are_not_mixed():
    entries = [{'name': 'Rosa Paulina PRAM', 'dni': '12345678', 'phone': '1123456789'},
               {'name': 'Rosa Paulina', 'dni': '87654321', 'phone': '1134567890'},
               {'name': 'Rosa Paulina', 'dni': '', 'phone': '1145678901'}]
    matches = related_phones('12345678', 'Rosa Paulina', entries)
    assert len(matches) == 1 and matches[0]['numero'] == '1123456789' and matches[0]['dni_exacto']
    assert related_phones('12345678', 'Rosa Paulina', [entries[1]]) == []


def test_ambiguous_numbers_are_not_silently_replaced():
    entries = [{'name': 'Rosa Paulina PRAM', 'phone': '1123456789'},
               {'name': 'Rosa Paulina', 'phone': '1134567890'},
               {'name': 'Rosa Paulina', 'phone': '+54 9 11 2345 6789'},
               {'name': 'Rosa Maria', 'phone': '1156789012'}]
    result = related_phones('', 'Rosa Paulina', entries)
    assert len(result) == 2
    assert {item['normalizado'] for item in result} == {'+5491123456789', '+5491134567890'}
    assert related_phones('', 'Rosa', entries) == []


def test_excel_index_preserves_profiles_without_dni_and_duplicates():
    index = DistributorIndex()
    index.add({'name': 'Rosa Paulina', 'dni': '12345678', 'phone': ''})
    index.add({'name': 'Rosa Paulina PRAM', 'dni': '12345678', 'phone': '1123456789'})
    index.add({'name': 'Persona Prueba', 'dni': '', 'phone': '1134567890'})
    assert len(index.records) == 3 and index['12345678']['ambiguous']
    assert related_phones('12345678', 'Rosa Paulina', index.records)[0]['numero'] == '1123456789'


def test_excel_index_with_only_missing_documents_is_not_empty():
    index = DistributorIndex()
    index.add({'name': 'Rosa Paulina PRAM', 'dni': '', 'phone': '1123456789'})
    assert index
    assert related_phones('', 'Rosa Paulina', index.records)[0]['numero'] == '1123456789'


def test_search_queries_dni_and_both_name_orders():
    response = SimpleNamespace(ok=True, json=AsyncMock(return_value={'total': 0, 'rows': []}))
    post = AsyncMock(return_value=response)
    cfg = {'base_url': 'https://example.invalid', 'request_timeout_ms': 5000}
    asyncio.run(_related_distributor_rows(SimpleNamespace(request=SimpleNamespace(post=post)), cfg, 'token', '12345678', 'Rosa Paulina PRAM', SimpleNamespace(warning=lambda *_: None)))
    import json
    filters = [json.loads(call.kwargs['form']['filter']) for call in post.await_args_list]
    assert filters == [{'dni': '12345678'}, {'apellido': 'ROSA'}, {'apellido': 'PAULINA'}]


def test_guide_search_uses_related_profile_without_changing_assigned_driver(tmp_path, monkeypatch):
    from contextlib import asynccontextmanager
    from app.busqueda_guias import service
    index = DistributorIndex()
    index.add({'name': 'Rosa Paulina', 'dni': '12345678', 'phone': ''})
    index.add({'name': 'Rosa Paulina PRAM', 'dni': '12345678', 'phone': '1123456789'})
    page = SimpleNamespace(goto=AsyncMock(return_value=None), url='https://example.invalid/')
    context = SimpleNamespace(pages=[page], request=object(), close=AsyncMock())
    chromium = SimpleNamespace(launch_persistent_context=AsyncMock(return_value=context))
    @asynccontextmanager
    async def playwright():
        yield SimpleNamespace(chromium=chromium)
    monkeypatch.setattr(service, 'async_playwright', playwright)
    monkeypatch.setattr(service, 'resolve_path', lambda *_: tmp_path)
    monkeypatch.setattr(service, 'epresis_settings', lambda cfg: {'base_url': 'https://example.invalid', 'request_timeout_ms': 1000})
    from app.descarga import auth
    monkeypatch.setattr(auth, 'ensure_authenticated', AsyncMock())
    monkeypatch.setattr(auth, 'extract_csrf_token', AsyncMock(return_value='test'))
    monkeypatch.setattr(service, '_resolve_one', AsyncMock(return_value=SimpleNamespace(retiro_id=12345, detected_type='Guía')))
    monkeypatch.setattr(service, '_filter_guide', AsyncMock(return_value={}))
    monkeypatch.setattr(service, '_details_from_row', lambda *_args, **_kw: {'foto': 'Sí', 'distribuidor_raw': '12345678 - Rosa, Paulina'})
    monkeypatch.setattr(service, '_scrape_labeled_values', AsyncMock(return_value={}))
    monkeypatch.setattr(service, '_merge_show', lambda details, _: details)
    monkeypatch.setattr(service, '_extract_distributor_reference', AsyncMock(return_value={'id': '42', 'name': 'Rosa Paulina', 'url': 'https://example.invalid/distribuidores/show/42'}))
    monkeypatch.setattr(service, '_scrape_distributor_show', AsyncMock(return_value={'dni': '12345678', 'name': 'Rosa Paulina', 'phone': ''}))
    monkeypatch.setattr(service, '_download_distributor_excel_index', AsyncMock(return_value=index))
    monkeypatch.setattr(service, '_related_distributor_rows', AsyncMock(return_value=[]))
    logger = SimpleNamespace(info=lambda *_: None, warning=lambda *_: None, exception=lambda *_: None)
    rows = asyncio.run(service.search_shipments({}, ['12345'], logger))
    assert rows[0]['distribuidor_nombre'] == 'Rosa Paulina'
    assert rows[0]['distribuidor_telefono'] == '1123456789'
    assert rows[0]['chofer_verificado'] is True
    assert 'PRAM' in rows[0]['telefono_fuente']


def test_prefer_mobile_and_fallback_to_valid_landline_field():
    from app.busqueda_guias.service import _distributor_from_excel_values, _extract_distributor_phone
    headers = ['codigo', 'telefono', 'celular']
    for mobile, expected in [('1123456789', '1123456789'), ('-', '1134567890'), ('', '1134567890')]:
        record = _distributor_from_excel_values(headers, ['12345678A', '1134567890', mobile])
        assert record['phone'] == expected
        assert _extract_distributor_phone(record) == expected
        matches = related_phones('12345678P', 'Rosa Paulina', [record])
        assert [item['numero'] for item in matches] == [expected]


def test_suffix_without_dash_and_name_only_fallback():
    from app.busqueda_guias.service import _parse_distributor_text
    assert _parse_distributor_text('12345678P Rosa, Paulina') == ('12345678', 'Rosa, Paulina')
    rows = [{'nombre': 'Paulina', 'apellido': 'Rósa PR PM', 'celular': '1123456789'},
            {'nombre': 'Paula', 'apellido': 'Rosa', 'telefono': '1134567890'}]
    assert [m['numero'] for m in related_phones('12345678A', 'Rosa, Paulina', rows)] == ['1123456789']
    assert not related_phones('', 'Rosa, Paulina Maria', rows)
