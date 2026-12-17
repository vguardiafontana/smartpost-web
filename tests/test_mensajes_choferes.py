from datetime import datetime
import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest

from app.core.state import StateDB
from app.mensajes_choferes.service import DEFAULT_TEMPLATES, normalize_phone, prepare, render, send_batch


def row(guide='12345', phone='011 15 2345 6789', driver='12'):
    return {'entrada': guide, 'guia': guide, 'distribuidor_id': driver,
            'distribuidor_nombre': 'Chofer de ejemplo', 'distribuidor_telefono': phone,
            'telefono_fuente': 'ficha', 'chofer_verificado': True,
            'cliente': 'Cliente', 'domicilio': 'Calle 123', 'telefono': 'DATOS DEL COMPRADOR'}


def test_argentine_phone_and_grouping_do_not_use_buyer_number():
    assert normalize_phone('011 15 2345 6789') == '+5491123456789'
    with pytest.raises(ValueError): normalize_phone('123')
    drafts, problems = prepare([row(), row('67890')], DEFAULT_TEMPLATES[0])
    assert not problems and len(drafts) == 1
    assert drafts[0]['telefono'] == '+5491123456789'
    assert drafts[0]['guias'] == ['12345', '67890']
    assert '12345' in drafts[0]['texto'] and '67890' in drafts[0]['texto']
    assert 'DATOS DEL COMPRADOR' not in drafts[0]['texto']


@pytest.mark.parametrize('raw, expected', [
    ('1121786957', '+5491121786957'),
    ('011 2178-6957', '+5491121786957'),
    ('1234567890', '+5491234567890'),
    ('+54 9 123 456-7890', '+5491234567890'),
])
def test_national_mobile_formats_allow_unclassified_prefixes(raw, expected):
    assert normalize_phone(raw) == expected
    assert normalize_phone(expected) == expected


def test_phone_rejects_incomplete_foreign_and_extension():
    for raw in ('123', '+1 202 555 0123', '1121786957 ext 42'):
        with pytest.raises(ValueError):
            normalize_phone(raw)


def test_chofer_con_dos_numeros_mantiene_seleccion(monkeypatch):
    from PySide6.QtWidgets import QApplication
    from app.gui.mensajes_choferes_page import DriverMessagesPage
    import app.gui.mensajes_choferes_page as module
    global _qt_app
    _qt_app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(module, 'load_config', lambda: {})
    item = row()
    item['distribuidor_telefonos'] = [
        {'numero': '011 15 2345 6789', 'origen': 'Teléfono · ficha del distribuidor'},
        {'numero': '011 15 3456 7890', 'origen': 'Celular · ficha del distribuidor'},
    ]
    page = DriverMessagesPage()
    page.search_done(True, [item], '')
    assert page.send.isEnabled()
    assert page.phone_choice.currentIndex() == 1
    page.phone_choice.setCurrentIndex(2)
    assert page.driver_phone.text() == '011 15 3456 7890'
    assert page.rows[0]['telefono_fuente'] == 'Celular · ficha del distribuidor'
    assert page.send.isEnabled()


def test_missing_identity_and_unsafe_variables_are_rejected():
    entry = row(); entry['chofer_verificado'] = False
    drafts, errors = prepare([entry], DEFAULT_TEMPLATES[0])
    assert drafts == [] and errors
    bad = dict(DEFAULT_TEMPLATES[0], individual='{guia.__class__}')
    with pytest.raises(ValueError): render(bad, [row()])


def test_simulated_batch_journals_and_stops_after_uncertain_result(tmp_path, monkeypatch):
    import app.delivery.gateway as gateway
    import app.delivery.whatsapp as whatsapp
    @asynccontextmanager
    async def fake_session(cfg, visible=True):
        yield SimpleNamespace(pages=[object()])
    monkeypatch.setattr(gateway, 'profile_session', fake_session)
    async def fake_send(page, phone, body, on_sending):
        on_sending()
        return {'status': 'unconfirmed', 'reason': 'Revisá el chat'}
    monkeypatch.setattr(gateway, 'enviar_texto', fake_send)
    monkeypatch.setattr(whatsapp, 'wait_until_logged_in', AsyncMock())
    drafts, _ = prepare([row(), row('88888', '011 15 3456 7890', '99')], DEFAULT_TEMPLATES[0])
    state = StateDB(tmp_path / 'state.sqlite')
    asyncio.run(send_batch({'whatsapp': {'engine': 'playwright'}}, drafts, '+5491199999999', state))
    found = {r['id']: r['status'] for r in state.driver_history()}
    assert found[drafts[0]['id']] == 'unconfirmed'
    assert found[drafts[1]['id']] == 'pending'
    state.close()


def test_template_persistence_preserves_deleted_defaults():
    from app.mensajes_choferes.service import initial_templates
    assert len(initial_templates({})) == 3
    assert initial_templates({'mensajes_choferes': {'plantillas': []}}) == []


_qt_app = None


def test_search_automatically_prepares_editable_preview(monkeypatch):
    from PySide6.QtWidgets import QApplication, QPushButton
    from app.gui.mensajes_choferes_page import DriverMessagesPage
    import app.gui.mensajes_choferes_page as module
    global _qt_app
    _qt_app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(module, 'load_config', lambda: {})
    page = DriverMessagesPage()
    page.search_done(True, [row()], '')
    assert len(page.drafts) == 1
    assert '12345' in page.preview.toPlainText()
    assert 'Chofer de ejemplo' in page.status.text()
    assert page.send.isEnabled()
    page.preview.setPlainText('Mensaje revisado')
    assert page.drafts[0]['texto'] == 'Mensaje revisado'
    texts = {button.text() for button in page.findChildren(QPushButton)}
    assert 'Preparar mensajes' not in texts
    assert 'Excluir mensaje' not in texts
    assert 'Separar pedidos' not in texts
    page.close()


def test_exact_registry_identity_without_internal_id_is_accepted():
    entry = row()
    entry['distribuidor_id'] = 'dni:12345678'
    entry['telefono_fuente'] = 'padrón por DNI'
    drafts, errors = prepare([entry], DEFAULT_TEMPLATES[0])
    assert len(drafts) == 1 and not errors


def test_registry_requires_exact_unambiguous_dni():
    from app.busqueda_guias.service import _exact_registry_identity
    assert _exact_registry_identity('12345678', {'dni':'12345678', 'phone':'0111523456789'})
    assert not _exact_registry_identity('12345678', {'dni':'87654321', 'phone':'0111523456789'})
    assert not _exact_registry_identity('12345678', {'dni':'12345678', 'phone':'0111523456789', 'ambiguous':'1'})
    assert not _exact_registry_identity('', {'dni':'12345678', 'phone':'0111523456789'})


def test_driver_dni_is_in_message_and_exposed_to_templates():
    first = row('12345'); first['distribuidor_dni'] = '30123456'
    second = row('67890'); second['distribuidor_dni'] = '30123456'
    one = render(DEFAULT_TEMPLATES[0], [first])
    grouped = render(DEFAULT_TEMPLATES[0], [first, second])
    assert '30123456 - Chofer de ejemplo' in one
    assert grouped.count('30123456 - Chofer de ejemplo') == 2
    custom = dict(DEFAULT_TEMPLATES[0], individual='{dni_chofer} {chofer}')
    assert render(custom, [first]) == '30123456 Chofer de ejemplo'
    first['distribuidor_dni'] = ''
    assert 'None' not in render(DEFAULT_TEMPLATES[0], [first])


def test_order_details_table_includes_same_search_fields(monkeypatch):
    from PySide6.QtWidgets import QApplication
    from app.gui.mensajes_choferes_page import DriverMessagesPage
    from app.gui.busqueda_guias_page import BusquedaGuiasPage
    import app.gui.mensajes_choferes_page as module
    global _qt_app
    _qt_app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(module, 'load_config', lambda: {})
    page = DriverMessagesPage()
    entry = row(); entry['distribuidor_dni'] = '30123456'
    page.search_done(True, [entry], '')
    names = [key for key, _, _ in page.columns]
    assert set(key for key, _, _ in BusquedaGuiasPage.COLUMNS if key != '__action__') <= set(names)
    assert page.orders.item(0, names.index('distribuidor_dni')).text() == '30123456'
    assert page.orders.item(0, names.index('distribuidor_telefono')).text() == entry['distribuidor_telefono']
    assert '30123456 - Chofer de ejemplo' in page.preview.toPlainText()
    page.close()


def test_missing_driver_dni_does_not_block_verified_driver():
    entry = row(); entry['distribuidor_dni'] = ''
    drafts, errors = prepare([entry], DEFAULT_TEMPLATES[0])
    assert not errors and len(drafts) == 1
    assert 'Chofer de ejemplo' in drafts[0]['texto']


def test_edit_phone_corrects_or_completes_without_losing_reviewed_message(monkeypatch):
    from PySide6.QtWidgets import QApplication
    from app.gui.mensajes_choferes_page import DriverMessagesPage
    import app.gui.mensajes_choferes_page as module
    global _qt_app
    _qt_app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(module, 'load_config', lambda: {})
    page = DriverMessagesPage()
    entry = row(); entry['distribuidor_telefono'] = ''
    entry['guia_distribuidor_dni'] = '30123456'
    entry['guia_distribuidor_nombre'] = 'Chofer de ejemplo'
    entry['distribuidor_id'] = ''
    entry['chofer_verificado'] = False
    page.search_done(True, [entry], '')
    assert not page.drafts
    page.phone_changed('011 15 2345 6789')
    assert page.drafts[0]['telefono'] == '+5491123456789'
    page.preview.setPlainText('Texto revisado a mano')
    page.phone_changed('1')
    assert not page.drafts
    page.phone_changed('011 15 3456 7890')
    assert page.drafts[0]['telefono'] == '+5491134567890'
    assert page.preview.toPlainText() == 'Texto revisado a mano'
    page.close()


def test_send_button_uses_background_worker_without_real_whatsapp(monkeypatch, tmp_path):
    import time
    from PySide6.QtWidgets import QApplication
    from app.gui.mensajes_choferes_page import DriverMessagesPage
    import app.gui.mensajes_choferes_page as module
    global _qt_app
    _qt_app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(module, 'load_config', lambda: {})
    monkeypatch.setattr(module, 'resolve_path', lambda *args: tmp_path / 'state.sqlite')
    called = []
    async def simulated(cfg, drafts, account, state, on_progress):
        called.append(drafts[0]['texto'])
        on_progress(0, {'status': 'sent', 'reason': ''})
    monkeypatch.setattr(module, 'send_batch', simulated)
    page = DriverMessagesPage()
    page.search_done(True, [row()], '')
    page.confirm_send()
    deadline = time.monotonic() + 5
    while page.thread is not None and time.monotonic() < deadline:
        _qt_app.processEvents()
        time.sleep(0.01)
    _qt_app.processEvents()
    assert page.thread is None
    assert len(called) == 1
    assert 'Enviado' in page.status.text()
    page.close()


def test_automatic_send_uses_direct_link_and_presses_enter(monkeypatch):
    from unittest.mock import AsyncMock, MagicMock
    from urllib.parse import parse_qs, urlparse
    from app.delivery.gateway import enviar_texto
    import app.delivery.whatsapp as whatsapp
    events = []
    page = MagicMock(); page.goto = AsyncMock()
    page.url = 'https://web.whatsapp.com/send?phone=5491123456789'
    chat = MagicMock()
    header = MagicMock(); header.wait_for = AsyncMock()
    textbox = MagicMock(); textbox.fill = AsyncMock()
    async def press(key): events.append(key)
    textbox.press = AsyncMock(side_effect=press)
    textbox_locator = MagicMock(); textbox_locator.first.wait_for = AsyncMock()
    chat.locator.side_effect = lambda selector: SimpleNamespace(first=header) if selector == 'header' else textbox_locator
    outgoing = MagicMock(); outgoing.count = AsyncMock(side_effect=[0, 1]); outgoing.last.is_visible = AsyncMock(return_value=True); outgoing.last.inner_text = AsyncMock(return_value='Mensaje de prueba')
    page.locator.side_effect = lambda selector: chat if selector == '#main' else outgoing
    monkeypatch.setattr(whatsapp, '_first_visible', AsyncMock(return_value=textbox))
    result = asyncio.run(enviar_texto(page, '+5491123456789', 'Mensaje de prueba', lambda: events.append('registrado')))
    assert result['status'] == 'sent'
    assert events == ['registrado', 'Enter']
    query = parse_qs(urlparse(page.goto.await_args.args[0]).query)
    assert query == {'phone': ['5491123456789'], 'text': ['Mensaje de prueba']}
    textbox.fill.assert_awaited_once_with('Mensaje de prueba')


def test_automatic_send_rejects_wrong_chat_before_pressing_enter():
    from unittest.mock import AsyncMock, MagicMock
    from app.delivery.gateway import enviar_texto
    page = MagicMock(); page.goto = AsyncMock()
    page.url = 'https://web.whatsapp.com/send?phone=5491133334444'
    called = []
    result = asyncio.run(enviar_texto(page, '+5491123456789', 'Mensaje', lambda: called.append(True)))
    assert result['status'] == 'not_sent'
    assert called == []


def test_ui_send_runs_actual_playwright_against_simulated_chat(monkeypatch, tmp_path):
    import os
    import time
    from contextlib import asynccontextmanager
    from PySide6.QtWidgets import QApplication
    from playwright.async_api import async_playwright
    from app.gui.mensajes_choferes_page import DriverMessagesPage
    import app.gui.mensajes_choferes_page as module
    import app.delivery.gateway as gateway
    import app.delivery.whatsapp as whatsapp
    browser_path = os.environ.get('SMARTPOST_TEST_BROWSER')
    if not browser_path or not __import__('pathlib').Path(browser_path).exists():
        pytest.skip('Navegador de prueba no configurado')
    global _qt_app
    _qt_app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(module, 'load_config', lambda: {'whatsapp': {'engine': 'playwright'}})
    monkeypatch.setattr(module, 'resolve_path', lambda *args: tmp_path / 'state.sqlite')
    monkeypatch.setattr(whatsapp, 'wait_until_logged_in', AsyncMock())
    html = '''<div id="main"><header>Chat de prueba</header><div id="messages"></div>
    <footer><div role="textbox" contenteditable="true"></div></footer></div>
    <script>document.querySelector('[role=textbox]').addEventListener('keydown', e => {
    if(e.key==='Enter'){ e.preventDefault(); const d=document.createElement('div');
    d.className='message-out'; d.innerText=e.target.innerText;
    document.getElementById('messages').appendChild(d); } });</script>'''
    @asynccontextmanager
    async def fake_session(cfg, visible=True):
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True, executable_path=browser_path)
            context = await browser.new_context()
            await context.route('**/*', lambda route: route.fulfill(status=200, content_type='text/html', body=html))
            try: yield context
            finally:
                await context.close(); await browser.close()
    monkeypatch.setattr(gateway, 'profile_session', fake_session)
    page = DriverMessagesPage(); page.search_done(True, [row()], '')
    page.confirm_send()
    deadline = time.monotonic() + 30
    while page.thread is not None and time.monotonic() < deadline:
        _qt_app.processEvents(); time.sleep(0.01)
    _qt_app.processEvents()
    assert page.thread is None, 'La tarea no terminó'
    assert 'Enviado' in page.status.text(), page.status.text()
    state = StateDB(tmp_path / 'state.sqlite')
    assert state.driver_history()[0]['status'] == 'sent'
    state.close(); page.close()


def test_new_visit_template_added_once_to_existing_config(monkeypatch):
    from app.mensajes_choferes.service import ensure_visit_template, initial_templates
    from app.core import config
    saved = []
    monkeypatch.setattr(config, 'save_config', lambda cfg: saved.append(True))
    cfg = {'mensajes_choferes': {'plantillas': [dict(DEFAULT_TEMPLATES[0])]}}
    ensure_visit_template(cfg)
    assert len(initial_templates(cfg)) == 2
    text = render(initial_templates(cfg)[-1], [row()])
    assert 'cliente indica que hubo una visita' in text
    assert '12345' in text and '¿Qué pasó con el pedido?' in text
    cfg['mensajes_choferes']['plantillas'].pop()
    ensure_visit_template(cfg)
    assert len(initial_templates(cfg)) == 1
    assert len(saved) == 1
