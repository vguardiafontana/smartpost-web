import asyncio
import json
import logging
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.cambio_estado_v2 import service
from app.cambio_estado.service import ResolvedGuide
from app.web import jobs
from app.web.security import WebSecuritySettings
from app.web.server import create_app


def test_mismo_pedido_con_dos_identificadores_no_se_cambia():
    rows = [{'input_value': '12345', 'retiro_id': 77, 'resolution_status': 'resolved'},
            {'input_value': '98765', 'retiro_id': 77, 'resolution_status': 'resolved'},
            {'input_value': '55555', 'retiro_id': 88, 'resolution_status': 'resolved'}]
    selected = service.clasificar_resueltos(rows, [70, 117, 70], '2026-10-19')
    assert [r['retiro_id'] for r in selected] == [88]
    assert all(r['resolution_status'] == 'error' for r in rows[:2])
    assert all('varios estados' in r['message'] for r in rows[:2])
    with pytest.raises(ValueError, match='más de un estado'):
        service.preparar_grupos([{'state_id': 70, 'identifiers': ['12345']},
                                {'state_id': 117, 'identifiers': ['12345']}])


def test_un_navegador_una_rendicion_y_una_confirmacion_por_planilla_estado(tmp_path, monkeypatch):
    from app.descarga import auth
    page = SimpleNamespace(goto=AsyncMock(return_value=SimpleNamespace(status=200)))
    context = SimpleNamespace(pages=[page], request=object(), close=AsyncMock())
    launch = AsyncMock(return_value=context)
    launcher = SimpleNamespace(chromium=SimpleNamespace(launch_persistent_context=launch))
    class Playwright:
        async def __aenter__(self): return launcher
        async def __aexit__(self, *args): pass
    monkeypatch.setattr(service, 'async_playwright', Playwright)
    monkeypatch.setattr(service, 'resolve_path', lambda cfg, key: tmp_path / key)
    monkeypatch.setattr(service, 'epresis_settings', lambda cfg: {'base_url': 'https://epresis.test'})
    monkeypatch.setattr(auth, 'ensure_authenticated', AsyncMock())
    monkeypatch.setattr(auth, 'extract_csrf_token', AsyncMock(return_value='token-falso'))
    async def resolve(context, api, csrf, settings, arrival, value, logger):
        return ResolvedGuide(value, retiro_id=int(value))
    monkeypatch.setattr(service, '_resolve_one', resolve)
    monkeypatch.setattr(service, '_prefetch_distributors', AsyncMock(return_value=[
        ({}, {}, {'id': '10'}), ({}, {}, {'id': '10'}), ({}, {}, {'id': '10'})]))
    monkeypatch.setattr(service, '_load_planilla_rows', AsyncMock(return_value=[
        {'retiro_id': n, 'rendido': 'SI'} for n in (12345, 23456, 34567)]))
    rendition = AsyncMock(return_value=7); monkeypatch.setattr(service, '_enable_rendition', rendition)
    requests = []
    async def post(ctx, url, payload, *args):
        requests.append((url, payload))
        return {'rows': [{'id': 501}]} if url.endswith('list-route-json') else {'status': 'ok'}
    monkeypatch.setattr(service, '_post_form', post)
    groups = [{'state_id': 70, 'identifiers': ['12345', '23456']}, {'state_id': 117, 'identifiers': ['34567']}]
    rows = asyncio.run(service.change_states_v2({}, groups, logging.getLogger('test'), selected_date='2026-10-19'))
    confirmations = [data for url, data in requests if url.endswith('confirmarRecepcionados')]
    assert [payload['estado_id'] for payload in confirmations] == ['70', '117']
    assert len(confirmations) == 2 and len(rows) == 3
    assert all(row['change_status'] == 'ok' for row in rows)
    assert launch.await_count == 1 and rendition.await_count == 1


def test_web_un_solo_lote_con_varios_estados_y_sin_duplicados(tmp_path, monkeypatch):
    monkeypatch.delenv('DATABASE_URL', raising=False)
    monkeypatch.setattr(jobs, 'resolve_path', lambda cfg, key: tmp_path / key)
    manager = jobs.JobManager(); monkeypatch.setattr(manager, 'start', lambda: None)
    app = create_app(security=WebSecuritySettings(pin='1234', session_secret='x'*64), manager=manager)
    body = {'text': '12345', 'state_id': 70, 'date': '2026-10-19', 'request_id': uuid4().hex,
            'groups': [{'text': '12345', 'state_id': 70}, {'text': '23456', 'state_id': 117}]}
    with TestClient(app, base_url='https://testserver') as client:
        client.post('/api/auth/login', json={'pin': '1234'})
        result = client.post('/api/jobs/start', json=body)
        assert result.status_code == 200
        assert result.json()['groups'] == [{'state_id': 70, 'identifiers': ['12345']},
                                           {'state_id': 117, 'identifiers': ['23456']}]
        assert client.post('/api/jobs/start', json=body).status_code == 200
        assert manager._queue.qsize() == 1
        changed = {**body, 'groups': [{'text': '12345', 'state_id': 70}, {'text': '23456', 'state_id': 39}]}
        assert client.post('/api/jobs/start', json=changed).status_code == 409
        conflicting = {**body, 'request_id': uuid4().hex,
                       'groups': [{'text': '12345', 'state_id': 70}, {'text': '12345', 'state_id': 117}]}
        assert client.post('/api/jobs/start', json=conflicting).status_code == 400
        assert manager._queue.qsize() == 1


def test_reintentar_solo_errores_conserva_el_estado_de_cada_pedido(tmp_path, monkeypatch):
    monkeypatch.delenv('DATABASE_URL', raising=False)
    monkeypatch.setattr(jobs, 'resolve_path', lambda cfg, key: tmp_path / key)
    manager = jobs.JobManager()
    groups = [{'state_id': 70, 'identifiers': ['12345', '23456']},
              {'state_id': 117, 'identifiers': ['34567']}]
    job = manager.create_job(['12345', '23456', '34567'], 70, groups=groups, selected_date='2026-10-19')
    job['status'] = 'completed'
    job['results'] = [
        {'input_value': '12345', 'resolution_status': 'resolved', 'change_status': 'ok'},
        {'input_value': '23456', 'resolution_status': 'resolved', 'change_status': 'error'},
        {'input_value': '34567', 'resolution_status': 'resolved', 'change_status': 'error'},
    ]
    manager._save(job)
    retry = manager.retry_failed(job['id'])
    assert retry['groups'] == [{'state_id': 70, 'identifiers': ['23456']},
                               {'state_id': 117, 'identifiers': ['34567']}]
    assert retry['selected_date'] == '2026-10-19'


@pytest.mark.skipif(not os.environ.get('SMARTPOST_TEST_BROWSER'), reason='Chromium local no configurado')
def test_web_celular_envia_varios_estados_en_una_solicitud():
    from playwright.async_api import async_playwright
    async def run():
        async with async_playwright() as p:
            browser = await p.chromium.launch(executable_path=os.environ['SMARTPOST_TEST_BROWSER'], headless=True)
            page = await browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
            submissions = []
            async def route_handler(route):
                path = route.request.url.split('https://smartpost.test', 1)[-1]
                if path == '/':
                    await route.fulfill(body=Path('app/web/static/index.html').read_text(encoding='utf-8'), content_type='text/html'); return
                if path.startswith('/static/'):
                    file = Path('app/web/static') / path.rsplit('/', 1)[-1].split('?', 1)[0]
                    if file.exists():
                        await route.fulfill(body=file.read_bytes(), content_type='text/css' if file.suffix == '.css' else 'application/javascript'); return
                data = {'authenticated': True} if path == '/api/session' else {'states': [{'id': 70, 'label': 'En ruta'}, {'id': 117, 'label': 'Reprogramación'}]}
                if path == '/api/jobs/start':
                    body = route.request.post_data_json; submissions.append(body)
                    data = {'id': body['request_id'], 'status': 'completed', 'identifiers': ['12345', '23456'], 'results': [], 'summary': {}}
                elif path.startswith('/api/jobs/'):
                    data = {'id': path.rsplit('/', 1)[-1], 'status': 'completed', 'identifiers': ['12345', '23456'], 'results': [], 'summary': {}}
                await route.fulfill(body=json.dumps(data), content_type='application/json')
            await page.route('**/*', route_handler)
            await page.goto('https://smartpost.test/')
            await page.locator('#openV2Btn').click()
            await page.locator('#bulkInput').fill('12345')
            await page.locator('#stateDate').fill('2026-10-19')
            await page.locator('#addStateGroup').click()
            await page.locator('.extra-state-input').fill('23456')
            await page.locator('.extra-state-select').select_option('117')
            await page.locator('#startBtn').click()
            await page.get_by_role('heading', name='Terminado', exact=True).wait_for()
            assert len(submissions) == 1
            assert submissions[0]['groups'] == [{'text': '12345', 'state_id': 70}, {'text': '23456', 'state_id': 117}]
            await browser.close()
    asyncio.run(run())
