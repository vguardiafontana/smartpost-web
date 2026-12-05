import os
import threading
import time
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

os.environ.setdefault('SMARTPOST_WEB_PIN', '246810')
os.environ.setdefault('SMARTPOST_WEB_SESSION_SECRET', 'x' * 64)

from app.web.etiquetas_jobs import LabelJobs
from app.web.report_jobs import _FileReportStore
from app.web.security import WebSecuritySettings
from app.web.server import create_app


class Manager:
    def __init__(self): self.operation_lock = threading.Lock()
    def start(self): pass
    def stop(self): pass


def wait_job(manager, job_id):
    for _ in range(300):
        job = manager.get(job_id)
        if job['status'] not in ('queued', 'running'):
            return job
        time.sleep(.01)
    pytest.fail('El trabajo simulado no terminó.')


def pedido():
    return {'cliente': 'Prueba', 'remito': '12345', 'calle': 'Calle', 'provincia': 'Buenos Aires',
            'localidad': 'Lanús', 'codigo_postal': '1824', 'cantidad': '1'}


def test_partial_guide_survives_error_and_cannot_be_duplicated(tmp_path):
    def runner(job, progress, created, result):
        created({'remito': '12345-01', 'guia': '123456',
                 'url': 'https://example.invalid/guias/remito/imprimir-guia?guia_id=123456'})
        raise RuntimeError('Falló el siguiente pedido')
    manager = LabelJobs(threading.Lock(), runner=runner, store=_FileReportStore(tmp_path))
    ident = uuid.uuid4().hex
    manager.create(ident, [pedido()])
    job = wait_job(manager, ident)
    assert job['status'] == 'failed' and job['results'][0]['guia'] == '123456'
    assert '123456' in job['url_todas']
    assert manager.create(ident, [pedido()])['status'] == 'failed'
    with pytest.raises(ValueError): manager.create(ident, [{**pedido(), 'cantidad': '2'}])


def test_png_saved_and_available_with_result(tmp_path):
    def runner(job, progress, created, result):
        item = {'remito': '12345-01', 'guia': '123456',
                'url': 'https://example.invalid/guias/remito/imprimir-guia?guia_id=123456'}
        created(item)
        png = tmp_path / 'label.png'; png.write_bytes(b'png-de-prueba')
        result({**item, 'png': str(png)})
    manager = LabelJobs(threading.Lock(), runner=runner, store=_FileReportStore(tmp_path / 'store'))
    ident = uuid.uuid4().hex
    manager.create(ident, [pedido()])
    job = wait_job(manager, ident)
    assert job['status'] == 'completed'
    assert manager.artifact(ident, job['results'][0]['artifact_id']) == b'png-de-prueba'
    assert 'pedidos' not in job
    app = create_app(security=WebSecuritySettings(pin='246810', session_secret='x' * 64), manager=Manager(), label_manager=manager)
    with TestClient(app, base_url='https://testserver') as client:
        path = '/api/etiquetas/' + ident + '/archivos/' + job['results'][0]['artifact_id']
        assert client.get(path).status_code == 401
        client.post('/api/auth/login', json={'pin': '246810'})
        response = client.get(path)
        assert response.status_code == 200 and response.content == b'png-de-prueba'
        assert response.headers['content-type'] == 'image/png'


def test_label_endpoints_auth_and_validation(tmp_path):
    labels = LabelJobs(threading.Lock(), runner=lambda *args: None, store=_FileReportStore(tmp_path))
    app = create_app(security=WebSecuritySettings(pin='246810', session_secret='x' * 64), manager=Manager(), label_manager=labels)
    with TestClient(app, base_url='https://testserver') as client:
        body = {'request_id': uuid.uuid4().hex, 'pedidos': [pedido()]}
        assert client.post('/api/etiquetas', json=body).status_code == 401
        client.post('/api/auth/login', json={'pin': '246810'})
        assert client.post('/api/etiquetas', json={**body, 'pedidos': [{**pedido(), 'calle': ''}]}).status_code == 400
        assert client.post('/api/etiquetas', json={**body, 'pedidos': [pedido(), pedido()]}).status_code == 400
        assert client.post('/api/etiquetas', json={**body, 'pedidos': [{**pedido(), 'cantidad': '999999999999'}]}).status_code == 400
        response = client.post('/api/etiquetas', json=body)
        assert response.status_code == 200
        job = wait_job(labels, response.json()['id'])
        assert client.get('/api/etiquetas/' + job['id']).json()['status'] == 'completed'


def test_restart_marks_running_job_interrupted(tmp_path):
    store = _FileReportStore(tmp_path)
    ident = uuid.uuid4().hex
    store.save({'id': ident, 'status': 'running', 'pedidos': [pedido()], 'results': [{'guia': '123456'}]})
    labels = LabelJobs(threading.Lock(), runner=lambda *args: None, store=store)
    assert labels.get(ident)['status'] == 'interrupted'
    assert labels.get(ident)['results'][0]['guia'] == '123456'


def test_mobile_search_and_show_links_without_creating_real_guides():
    from playwright.sync_api import sync_playwright
    browser_path = Path(os.environ.get('SMARTPOST_TEST_CHROMIUM') or '')
    if not browser_path.is_file():
        pytest.skip('Falta el navegador de pruebas')
    root = Path('app/web/static')
    ident = uuid.uuid4().hex
    submitted = []
    def respond(route):
        url = route.request.url
        if '/api/session' in url: return route.fulfill(json={'today': '2026-12-05'})
        if '/api/states' in url: return route.fulfill(json={'states': []})
        if '/api/search-guides' in url:
            return route.fulfill(json={'rows': [{**pedido(), 'entrada': '12345', 'guia': '12345'}]})
        if url.endswith('/api/etiquetas'):
            submitted.append(route.request.post_data_json)
            return route.fulfill(json={'id': ident, 'status': 'queued'})
        if '/api/etiquetas/' in url:
            return route.fulfill(json={'id': ident, 'status': 'completed', 'message': 'Listo',
                'results': [{'guia': '123456', 'remito': '12345-01', 'url': 'https://example.invalid/etiqueta', 'png_error': 'No hay PNG'}],
                'url_todas': 'https://example.invalid/todas'})
        name = url.split('/')[-1].split('?')[0] or 'index.html'
        path = root / name
        if not path.is_file(): return route.fulfill(status=404)
        mime = 'text/html' if name.endswith('.html') else 'text/javascript' if name.endswith('.js') else 'text/css'
        return route.fulfill(status=200, content_type=mime, body=path.read_bytes())
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, executable_path=str(browser_path))
        page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
        page.route('**/*', respond)
        page.goto('https://smartpost.test/')
        page.locator('#openEtiquetasBtn').click()
        page.locator('#etiquetasInput').fill('12345')
        page.locator('#etiquetasSearch').click()
        page.locator('[data-label-field="cantidad"]').fill('2')
        page.locator('#etiquetasCreate').click()
        page.locator('#etiquetasAll').wait_for(state='visible')
        assert submitted[0]['pedidos'][0]['cantidad'] == '2'
        assert page.locator('#etiquetasAll').get_attribute('href') == 'https://example.invalid/todas'
        assert page.get_by_text('No hay PNG').is_visible()
        browser.close()
