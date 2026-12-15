import json
import urllib.error
import urllib.request
from pathlib import Path

import pytest


def test_transfer_is_local_authenticated_and_one_use():
    from app.denuncias.local_transfer import Transfer
    transfer = Transfer({'driver': {'name': 'Ejemplo'}})
    _, port, token = transfer.clipboard.split(':')
    url = f'http://127.0.0.1:{port}/denuncia'
    try:
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(url, timeout=3)
        assert error.value.code == 403
        request = urllib.request.Request(url, headers={'Authorization': f'Bearer {token}'})
        with urllib.request.urlopen(request, timeout=3) as response:
            assert json.load(response) == {'driver': {'name': 'Ejemplo'}}
        try:
            urllib.request.urlopen(request, timeout=3)
            pytest.fail('La clave no debe servir dos veces')
        except (urllib.error.URLError, ConnectionError, OSError):
            pass
    finally:
        transfer.close()


def test_extension_fills_only_identified_visible_fields_and_emits_events():
    from playwright.sync_api import sync_playwright
    import os
    # This test loads fixture HTML and extension code, not a Chrome user profile.
    browser_path = Path(os.environ.get('SMARTPOST_TEST_CHROMIUM') or r'C:\Program Files\Google\Chrome\Application\chrome.exe')
    if not browser_path.exists():
        pytest.skip('Chrome no está disponible para la prueba simulada')
    extension = Path('extension-denuncias')
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, executable_path=str(browser_path))
        page = browser.new_page()
        page.set_content('''<label for="name">Nombre</label><input id="name">
            <label for="dni">Número de Documento</label><input id="dni">
            <label for="dob">Fecha de nacimiento</label><input type="date" id="dob">
            <label for="other">Dato sin relación</label><input id="other">
            <button id="send">ENVIAR</button>''')
        page.evaluate('''() => {window.events=[]; window.sent=false;
            document.addEventListener('input', e=>events.push('input:'+e.target.id));
            document.addEventListener('change', e=>events.push('change:'+e.target.id));
            document.querySelector('#send').onclick=()=>window.sent=true;
            window.chrome={runtime:{onMessage:{addListener:f=>window.listener=f}}};}''')
        page.add_script_tag(content=(extension / 'selectors.js').read_text(encoding='utf-8'))
        page.add_script_tag(content=(extension / 'content.js').read_text(encoding='utf-8'))
        result = page.evaluate('''() => {let answer; window.listener({type:'smartpost-fill',data:{driver:{name:'Ana',dni:'12345678',birth_date:'01/02/2000'},incident:{},narrative:''}},null,r=>answer=r);return answer}''')
        assert 'Completé 3' in result['message']
        assert page.locator('#name').input_value() == 'Ana'
        assert page.locator('#dob').input_value() == '2000-02-01'
        assert page.locator('#other').input_value() == ''
        assert page.evaluate('window.sent') is False
        assert page.evaluate('window.events') == ['input:name','change:name','input:dni','change:dni','input:dob','change:dob']
        browser.close()


def test_import_pdf_preserves_original_and_creates_seller_messages(tmp_path, monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    from PySide6.QtWidgets import QApplication
    from app.gui import denuncias_page as module
    from app.denuncias.history import downloaded_reports
    app = QApplication.instance() or QApplication([])
    original = tmp_path / 'original.pdf'
    original.write_bytes(b'%PDF-1.4\ncontenido de prueba')
    destination = tmp_path / 'guardadas'
    monkeypatch.setattr(module, 'load_config', lambda: {})
    monkeypatch.setattr(module, 'resolve_path', lambda *_: destination)
    monkeypatch.setattr(module.QFileDialog, 'getOpenFileName', lambda *_: (str(original), ''))
    monkeypatch.setattr(module.QMessageBox, 'information', lambda *_: None)
    monkeypatch.setattr(module.QMessageBox, 'question', lambda *_: module.QMessageBox.Yes)
    page = module.DenunciasPage()
    page._extension_shipments = [{'seller':'SELLER', 'remito':'12345'}]
    page._import_extension_pdf()
    entries = downloaded_reports(destination)
    assert original.exists() and len(entries) == 1
    assert entries[0]['sellers'][0]['remitos'] == ['12345']
    assert page._latest_denuncia['sellers'][0]['seller'] == 'SELLER'
    page.close()
