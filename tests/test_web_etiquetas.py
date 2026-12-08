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
    return {'cliente': 'Prueba', 'remito': '12345', 'destinatario': 'Persona de prueba', 'calle': 'Calle', 'provincia': 'Buenos Aires',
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
        second = {'remito': '12345-02', 'guia': '123457',
                  'url': 'https://example.invalid/guias/remito/imprimir-guia?guia_id=123457'}
        created(second)
        result({**second, 'png': str(tmp_path / 'archivo-no-disponible.png')})
    manager = LabelJobs(threading.Lock(), runner=runner, store=_FileReportStore(tmp_path / 'store'))
    ident = uuid.uuid4().hex
    manager.create(ident, [pedido()])
    job = wait_job(manager, ident)
    assert job['status'] == 'completed'
    assert manager.download(ident, job['results'][0]['artifact_id']) == ('etiqueta_123456.png', b'png-de-prueba')
    assert job['results'][1]['png_error']
    assert 'artifact_id' not in job['results'][1]
    assert 'guia_id=123456,123457' in job['url_todas']
    assert 'pedidos' not in job
    app = create_app(security=WebSecuritySettings(pin='246810', session_secret='x' * 64), manager=Manager(), label_manager=manager)
    with TestClient(app, base_url='https://testserver') as client:
        path = '/api/etiquetas/' + ident + '/archivos/' + job['results'][0]['artifact_id']
        assert client.get(path).status_code == 401
        client.post('/api/auth/login', json={'pin': '246810'})
        response = client.get(path)
        assert response.status_code == 200 and response.content == b'png-de-prueba'
        assert response.headers['content-type'] == 'image/png'
        assert 'etiqueta_123456.png' in response.headers['content-disposition']


def test_label_endpoints_auth_and_validation(tmp_path):
    labels = LabelJobs(threading.Lock(), runner=lambda *args: None, store=_FileReportStore(tmp_path))
    app = create_app(security=WebSecuritySettings(pin='246810', session_secret='x' * 64), manager=Manager(), label_manager=labels)
    with TestClient(app, base_url='https://testserver') as client:
        body = {'request_id': uuid.uuid4().hex, 'pedidos': [pedido()]}
        assert client.post('/api/etiquetas', json=body).status_code == 401
        client.post('/api/auth/login', json={'pin': '246810'})
        assert client.post('/api/etiquetas', json={**body, 'pedidos': [{**pedido(), 'calle': ''}]}).status_code == 400
        missing = client.post('/api/etiquetas', json={**body, 'pedidos': [{**pedido(), 'destinatario': ''}]})
        assert missing.status_code == 400 and 'destinatario' in missing.json()['detail']
        assert client.post('/api/etiquetas', json={**body, 'pedidos': [pedido(), pedido()]}).status_code == 400
        assert client.post('/api/etiquetas', json={**body, 'pedidos': [{**pedido(), 'cantidad': '999999999999'}]}).status_code == 400
        response = client.post('/api/etiquetas', json=body)
        assert response.status_code == 200
        job = wait_job(labels, response.json()['id'])
        assert client.get('/api/etiquetas/' + job['id']).json()['status'] == 'completed'


def test_web_label_search_and_creation_preserve_address_and_accept_text_quantity(tmp_path, monkeypatch):
    from app.busqueda_guias.service import _details_from_row, _label_details
    from app.etiquetas.preparacion import preparar_remitos
    from app.web import etiquetas_jobs

    address_rows = [
        {'comprador': {'calle': 'San Martín', 'full_address': 'San Martín 1420, Piso 3'}},
        {'comprador': {'calle': 'Calle 12', 'altura': '0'}, 'dato_flex': {'street_number': 210}},
        {'domicilio': 'Belgrano 890B Depto 4'},
        {'comprador': {'calle': 'Mitre', 'full_address': 'Mitre'}},
    ]
    labels_from_show = [{}, {}, {}, {'sender_altura': '778', 'Altura': '314'}]
    rows = []
    for i, (row, fields) in enumerate(zip(address_rows, labels_from_show)):
        address = _label_details(_details_from_row(row, str(i), for_labels=True), fields)
        rows.append({**pedido(), 'remito': str(12345 + i),
                     **{key: address[key] for key in ('calle', 'altura', 'piso', 'dpto')}})
    created = []

    async def create_simulated(_cfg, pedidos, _folder, _progress, **_callbacks):
        for item in pedidos:
            remitos = preparar_remitos(item['remito'], item['cantidad'], set())
            created.append((item['calle'], item['altura'], [r.remito for r in remitos]))

    monkeypatch.setattr(etiquetas_jobs, 'crear_etiquetas', create_simulated)
    monkeypatch.setattr(etiquetas_jobs, 'resolve_path', lambda *_: tmp_path)
    labels = LabelJobs(threading.Lock(), store=_FileReportStore(tmp_path / 'store'))
    app = create_app(security=WebSecuritySettings(pin='246810', session_secret='x' * 64),
                     manager=Manager(), label_manager=labels, label_search_runner=lambda _ids: rows)
    with TestClient(app, base_url='https://testserver') as client:
        assert client.post('/api/etiquetas/buscar', json={'text': '12345'}).status_code == 401
        client.post('/api/auth/login', json={'pin': '246810'})
        response = client.post('/api/etiquetas/buscar', json={'text': '12345'})
        assert response.status_code == 200
        pedidos = response.json()['rows']
        assert [(row['calle'], row['altura']) for row in pedidos] == [
            ('San Martín', '1420'), ('Calle 12', '210'), ('Belgrano', '890B'), ('Mitre', '314'),
        ]
        assert pedidos[0]['piso'] == '3'
        assert pedidos[2]['dpto'] == '4'
        pedidos.append({**pedido(), 'remito': '12349', 'calle': 'Calle 9'})
        pedidos[0]['cantidad'] = '2'
        body = {'request_id': uuid.uuid4().hex, 'pedidos': pedidos}
        bad_orders = [{**pedidos[0], 'cantidad': 1.5}]
        assert client.post('/api/etiquetas', json={**body, 'pedidos': bad_orders}).status_code == 400
        response = client.post('/api/etiquetas', json=body)
        assert response.status_code == 200
        job = wait_job(labels, response.json()['id'])
        assert job['status'] == 'completed', job['error']
        assert created[0] == ('San Martín', '1420', ['12345-01', '12345-02'])
        assert created[-1] == ('Calle 9', '0', ['12349-01'])


@pytest.mark.parametrize(('calle', 'domicilio', 'esperado'), [
    ('Calle 9', 'Calle 9', ('Calle 9', '0')),
    ('San Martín', 'San Martín S/N', ('San Martín', '0')),
    ('', 'Av. 9 de Julio N° 1345, Primer Piso', ('Av. 9 de Julio', '1345')),
    ('', 'Calle 12 345 piso 3', ('Calle 12', '345')),
    ('', 'Ruta 3, Piso 2', ('Ruta 3', '0')),
])
def test_label_address_distinguishes_house_number_from_street_and_floor(calle, domicilio, esperado):
    from app.etiquetas.preparacion import direccion_etiqueta
    assert direccion_etiqueta(calle, '', domicilio) == esperado


def test_restart_marks_running_job_interrupted(tmp_path):
    store = _FileReportStore(tmp_path)
    ident = uuid.uuid4().hex
    store.save({'id': ident, 'status': 'running', 'pedidos': [pedido()], 'results': [{'guia': '123456'}]})
    labels = LabelJobs(threading.Lock(), runner=lambda *args: None, store=store)
    assert labels.get(ident)['status'] == 'interrupted'
    assert labels.get(ident)['results'][0]['guia'] == '123456'


def test_label_search_acknowledges_before_epresis_responds(tmp_path):
    started, release = threading.Event(), threading.Event()
    calls = []

    def runner(ids):
        calls.append(ids)
        started.set()
        if not release.wait(timeout=3):
            raise TimeoutError('El servidor debe responder antes de completar la búsqueda.')
        return [pedido()]

    labels = LabelJobs(threading.Lock(), store=_FileReportStore(tmp_path))
    app = create_app(security=WebSecuritySettings(pin='246810', session_secret='x' * 64),
                     manager=Manager(), label_manager=labels, label_search_runner=runner)
    with TestClient(app, base_url='https://testserver') as client:
        client.post('/api/auth/login', json={'pin': '246810'})
        request_id = uuid.uuid4().hex
        body = {'text': '12345', 'request_id': request_id}
        route = '/api/etiquetas/buscar'
        try:
            response = client.post(route, json=body)
            assert response.json()['status'] == 'running'
            assert started.wait(timeout=1)
            assert client.post(route, json=body).json()['id'] == request_id
            assert client.post(route, json={**body, 'text': '55555'}).status_code == 409
            job_url = route + '/' + request_id
            assert client.get(job_url).json()['status'] == 'running'
        finally:
            release.set()
        for _ in range(50):
            job = client.get(job_url).json()
            if job['status'] != 'running':
                break
            time.sleep(.01)
        assert job['status'] == 'completed'
        assert job['rows'] == [pedido()]
        assert calls == [['12345']]


def test_mobile_search_and_show_links_without_creating_real_guides():
    from playwright.sync_api import sync_playwright
    browser_path = Path(os.environ.get('SMARTPOST_TEST_CHROMIUM') or '')
    if not browser_path.is_file():
        pytest.skip('Falta el navegador de pruebas')
    root = Path('app/web/static')
    ident = uuid.uuid4().hex
    submitted = []
    polls = []
    search_polls = []
    searches = []
    def respond(route):
        url = route.request.url
        if '/api/session' in url: return route.fulfill(json={'today': '2026-12-05'})
        if '/api/states' in url: return route.fulfill(json={'states': []})
        if url.endswith('/api/etiquetas/buscar'):
            request = route.request.post_data_json
            searches.append(request['request_id'])
            return route.fulfill(json={'id': request['request_id'], 'status': 'running', 'message': 'Buscando…'})
        if '/api/etiquetas/buscar/' in url:
            search_polls.append(url.rsplit('/', 1)[-1])
            if len(search_polls) == 1:
                return route.fulfill(status=502)
            return route.fulfill(json={'status': 'completed',
                'rows': [{**pedido(), 'entrada': '12345', 'guia': '12345', 'altura': '1420'}]})
        if url.endswith('/api/etiquetas'):
            submitted.append(route.request.post_data_json)
            if len(submitted) == 1:
                return route.fulfill(status=502)
            return route.fulfill(json={'id': ident, 'status': 'queued'})
        if '/api/etiquetas/' in url:
            polls.append(url)
            if len(polls) == 1:
                return route.fulfill(json={'id': ident, 'status': 'running', 'message': 'Preparando etiqueta'})
            return route.fulfill(json={'id': ident, 'status': 'completed', 'message': 'Listo',
                'results': [{'guia': '123456', 'remito': '12345-01', 'existente': True, 'url': 'https://example.invalid/etiqueta', 'png_error': 'No hay PNG'}],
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
        assert page.locator('[data-label-field="altura"]').input_value() == '1420'
        page.locator('[data-label-field="cantidad"]').fill('2')
        page.locator('#etiquetasCreate').click()
        page.locator('#etiquetasScreenLock').wait_for(state='visible')
        page.locator('#etiquetasAll').wait_for(state='visible')
        assert len(submitted) == 2 and submitted[0] == submitted[1]
        assert search_polls == searches * 2
        assert submitted[0]['pedidos'][0]['cantidad'] == '2'
        assert page.locator('#etiquetasAll').get_attribute('href') == 'https://example.invalid/todas'
        assert page.get_by_text('No hay PNG').is_visible()
        assert page.get_by_text('Guía 123456 · Existente').is_visible()
        browser.close()
