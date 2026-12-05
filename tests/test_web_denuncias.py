import os
import threading
from dataclasses import asdict
from pathlib import Path

import pytest

from fastapi.testclient import TestClient

os.environ.setdefault('SMARTPOST_WEB_PIN', '246810')
os.environ.setdefault('SMARTPOST_WEB_SESSION_SECRET', 'x' * 64)

from app.web.security import WebSecuritySettings
from app.web.server import create_app


class Manager:
    def __init__(self): self.operation_lock = threading.Lock()
    def start(self): pass
    def stop(self): pass


def test_denuncias_endpoint_requires_session_and_validates_input():
    received = []
    app = create_app(security=WebSecuritySettings(pin='246810', session_secret='x' * 64),
                     manager=Manager(), denuncia_runner=lambda ids: received.append(ids) or {'driver': {}, 'shipments': []})
    with TestClient(app, base_url='https://testserver') as client:
        assert client.post('/api/denuncias/buscar', json={'text': '12345'}).status_code == 401
        assert client.post('/api/auth/login', json={'pin': '246810'}).status_code == 200
        assert client.post('/api/denuncias/buscar', json={'text': 'sin números'}).status_code == 400
        response = client.post('/api/denuncias/buscar', json={'text': '12345\n12345\n98765432100'})
        assert response.status_code == 200
        assert response.headers['cache-control'] == 'no-store'
        assert received == [['12345', '98765432100']]


def test_denuncias_reuses_desktop_data_and_warns_missing(monkeypatch):
    from app.denuncias.models import Driver, Shipment
    from app.web import denuncias
    async def lookup(cfg, entries, logger):
        return ([Shipment(query='12345', guia='12345', seller='Cliente', remito='001', address='Calle 12', locality='Lanús'),
                 Shipment(query='99999')], Driver(name='Ejemplo', dni='12345678'))
    monkeypatch.setattr(denuncias, 'resolve_shipments_and_driver', lookup)
    result = denuncias.buscar_denuncia({}, ['12345', '99999'], threading.Lock())
    assert result['driver'] == asdict(Driver(name='Ejemplo', dni='12345678'))
    assert result['incident']['street'] == 'Calle' and result['incident']['number'] == '12'
    assert result['unresolved'] == ['99999']
    assert '001' in result['narrative'] and result['messages'][0]['seller'] == 'Cliente'


def test_denuncias_failure_does_not_expose_private_details():
    def fail(ids): raise RuntimeError('detalle privado')
    app = create_app(security=WebSecuritySettings(pin='246810', session_secret='x' * 64), manager=Manager(), denuncia_runner=fail)
    with TestClient(app, base_url='https://testserver') as client:
        client.post('/api/auth/login', json={'pin': '246810'})
        response = client.post('/api/denuncias/buscar', json={'text': '12345'})
        assert response.status_code == 503
        assert 'detalle privado' not in response.text


def test_denuncias_mobile_view_allows_editing_and_copying():
    from playwright.sync_api import sync_playwright
    browser_path = Path(os.environ.get('LOCALAPPDATA', '')) / 'SmartPost-Desarrollo/playwright-browsers/chromium-1254/chrome-win64/chrome.exe'
    if not browser_path.is_file():
        pytest.skip('Falta el navegador de pruebas')
    root = Path('app/web/static')
    def respond(route):
        url = route.request.url
        if '/api/session' in url:
            return route.fulfill(json={'today': '2026-12-04'})
        if '/api/states' in url:
            return route.fulfill(json={'states': []})
        if '/api/denuncias/buscar' in url:
            return route.fulfill(json={'shipments': [{'query': '12345', 'guia': '12345', 'seller': 'Prueba', 'remito': '001'}],
                'driver': {'name': 'Juan'}, 'incident': {'date': '04/12/2026'}, 'narrative': 'Texto inicial',
                'messages': [{'seller': 'Prueba', 'message': 'Mensaje seller'}], 'unresolved': []})
        name = url.split('/')[-1].split('?')[0] or 'index.html'
        path = root / name
        if not path.is_file(): return route.fulfill(status=404)
        mime = 'text/html' if name.endswith('.html') else 'text/javascript' if name.endswith('.js') else 'text/css'
        return route.fulfill(status=200, content_type=mime, body=path.read_bytes())
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, executable_path=str(browser_path))
        page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
        page.add_init_script("Object.defineProperty(navigator, 'clipboard', {value:{writeText: async text => {window.copiedText=text}}})")
        page.route('**/*', respond)
        page.goto('https://smartpost.test/')
        page.locator('#openDenunciasBtn').click()
        assert page.get_by_role('link', name='Ir a la página de denuncias').get_attribute('href') == 'https://seguridad.gba.gob.ar/#/robo-otros'
        page.locator('#denunciasInput').fill('12345')
        page.locator('#buscarDenunciaBtn').click()
        field = page.locator('.denuncia-field').filter(has_text='Relato de los hechos')
        field.locator('textarea').fill('Relato corregido')
        field.get_by_role('button', name='Copiar').click()
        assert page.evaluate('window.copiedText') == 'Relato corregido'
        assert page.locator('#denunciasResults textarea').last.input_value() == 'Mensaje seller'
        browser.close()
