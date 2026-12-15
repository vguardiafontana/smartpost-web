import os
import threading
from pathlib import Path
import json
import pytest

os.environ.setdefault('SMARTPOST_WEB_PIN', '246810')
os.environ.setdefault('SMARTPOST_WEB_SESSION_SECRET', 'x' * 64)

from fastapi.testclient import TestClient
from app.web.security import WebSecuritySettings
from app.web.server import create_app


class Manager:
    def __init__(self):
        self.operation_lock = threading.Lock()
    def start(self): pass
    def stop(self): pass


def test_driver_phone_validation_and_search_use_driver_not_recipient():
    app = create_app(security=WebSecuritySettings(pin='246810', session_secret='x'*64),
                     manager=Manager(), search_runner=lambda ids: [
                         {'guia': ids[0], 'telefono': '011 15 9999 9999',
                          'distribuidor_telefono': '011 15 2345 6789'},
                         {'guia': '2', 'distribuidor_telefono': '123'},
                         {'guia': '3', 'distribuidor_telefono': '1123456789'}])
    with TestClient(app, base_url='https://testserver') as client:
        assert client.post('/api/driver-phone', json={'phone': '011 15 2345 6789'}).status_code == 401
        assert client.post('/api/auth/login', json={'pin': '246810'}).status_code == 200
        rows = client.post('/api/search-guides', json={'text': '12345'}).json()['rows']
        assert rows[0]['whatsapp_phone'] == '+5491123456789'
        assert rows[1]['whatsapp_phone'] == ''
        assert rows[2]['whatsapp_phone'] == '+5491123456789'
        assert rows[2]['whatsapp_assumed_mobile'] is True
        assert client.post('/api/driver-phone', json={'phone': '+54 9 11 2345-6789'}).json()['phone'] == '+5491123456789'
        local = client.post('/api/driver-phone', json={'phone': '1123456789'}).json()
        assert local == {'phone': '+5491123456789', 'assumed_mobile': True}
        assert client.post('/api/driver-phone', json={'phone': '1121786957'}).json()['phone'] == '+5491121786957'
        assert client.post('/api/driver-phone', json={'phone': '1234567890'}).json()['phone'] == '+5491234567890'
        assert client.post('/api/driver-phone', json={'phone': '123'}).status_code == 400


def test_mobile_links_and_editable_message_without_opening_whatsapp():
    from playwright.sync_api import sync_playwright
    import os
    chrome = Path(os.environ.get('SMARTPOST_TEST_CHROMIUM') or r'C:\Program Files\Google\Chrome\Application\chrome.exe')
    if not chrome.exists():
        pytest.skip('Chrome no está disponible para la prueba simulada')
    static = Path('app/web/static')
    row = {'entrada': '12345', 'guia': '12345', 'distribuidor_nombre': 'Chofer ejemplo',
           'distribuidor_dni': '12345678', 'distribuidor_telefono': '011 15 2345 6789',
           'whatsapp_phone': '+5491123456789', 'telefono': '011 15 9999 9999'}

    def respond(route):
        url = route.request.url
        if '/api/session' in url:
            data = {'today': '2026-11-29'}
        elif '/api/states' in url:
            data = {'states': []}
        elif '/api/search-guides' in url:
            data = {'rows': [row], 'found': 1, 'errors': 0}
        elif '/api/driver-phone' in url:
            data = {'phone': '+5491134567890'}
        elif '/api/' in url:
            data = {}
        else:
            name = url.split('/')[-1].split('?')[0] or 'index.html'
            path = static / name
            if not path.is_file():
                return route.fulfill(status=404, body='')
            mime = 'text/html' if name.endswith('.html') else 'text/javascript' if name.endswith('.js') else 'text/css'
            return route.fulfill(status=200, content_type=mime, body=path.read_bytes())
        return route.fulfill(status=200, content_type='application/json', body=json.dumps(data))

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, executable_path=str(chrome))
        page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
        page.route('**/*', respond)
        page.goto('https://smartpost.test/')
        page.locator('#openSearchBtn').click()
        page.locator('#searchInput').fill('12345')
        page.locator('#searchBtn').click()
        link = page.locator('#searchRows .phone-link')
        assert link.get_attribute('href') == 'https://wa.me/5491123456789'
        page.locator('[data-home]').last.click()
        page.locator('#openDriverMessagesBtn').click()
        page.locator('#driverSearchInput').fill('12345')
        page.locator('#driverSearchBtn').click()
        message = page.locator('.driver-message')
        assert '12345678' in message.input_value()
        message.fill('Texto editado & listo')
        assert page.locator('.driver-link').get_attribute('href') == 'https://wa.me/5491123456789?text=Texto%20editado%20%26%20listo'
        page.locator('.driver-phone').fill('011 15 3456 7890')
        page.wait_for_function("document.querySelector('.driver-link').getAttribute('href')?.includes('5491134567890')")
        assert 'Texto%20editado' in page.locator('.driver-link').get_attribute('href')
        page.locator('.driver-phone').fill('123')
        assert page.locator('.driver-link').get_attribute('aria-disabled') == 'true'
        assert page.locator('.driver-link').is_visible()
        page.locator('.driver-phone').fill('011 15 3456 7890')
        page.wait_for_function("document.querySelector('.driver-link').getAttribute('aria-disabled') === 'false'")
        browser.close()
