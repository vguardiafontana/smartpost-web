import asyncio
import csv
import logging
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from openpyxl import load_workbook

from app.core.models import RunContext
from app.pipeline import orchestrator
from app.procesamiento.rules import EXPECTED_HEADERS
from app.reportes.filter_reports import defaults, validate
from app.visitas.portable_excel import convert_visits_csv_to_xlsx_portable


def options(**kwargs):
    return {'visitas': kwargs.get('visitas', False), 'sameday': kwargs.get('sameday', False),
            'custom': kwargs.get('custom', [])}


def test_options_are_independent_and_validate_names_and_states():
    assert defaults({'visitas': {'enabled': False}}) == options()
    cfg = {'sellers': [{'seller': 'Comercio'}]}
    report = {'name': 'En ruta FLEX', 'states': [70, 117], 'service': 'FLEX', 'group': 'Grupo'}
    result = validate(options(visitas=False, sameday=True, custom=[report]), cfg, require_group=True)
    assert result['sameday'] and not result['visitas'] and result['custom'][0]['states'] == [70, 117]
    with pytest.raises(ValueError): validate(options(custom=[{**report, 'name': 'Comercio'}]), cfg)
    with pytest.raises(ValueError): validate(options(custom=[{**report, 'states': [999999]}]), cfg)
    with pytest.raises(ValueError): validate(options(custom=[{**report, 'group': ''}]), cfg, require_group=True)


def test_desktop_options_save_without_overwriting_existing_configuration(monkeypatch):
    from app.core import config
    from app.reportes import filter_reports
    cfg = {'sellers': [{'seller': 'Comercio', 'whatsapp_group': 'Grupo comercio'}],
           'visitas': {'enabled': True, 'whatsapp_group': 'Grupo visitas'},
           'desktop_report_seller_overrides': []}
    saved = []
    monkeypatch.setattr(config, 'load_config', lambda: cfg)
    monkeypatch.setattr(config, 'save_config', lambda value: saved.append(value.copy()))
    filter_reports.save_desktop(options(sameday=True, custom=[{'name': 'Ruta', 'states': [70], 'group': 'Otro grupo'}]))
    assert saved[0]['sellers'][0]['whatsapp_group'] == 'Grupo comercio'
    assert saved[0]['visitas']['whatsapp_group'] == 'Grupo visitas'
    assert saved[0]['visitas']['enabled'] is False
    assert saved[0]['reportes_por_filtro']['visitas'] is False
    assert saved[0]['reportes_por_filtro']['sameday'] is True


def test_desktop_independent_toggles_and_filtered_delivery(tmp_path, monkeypatch):
    report = {'id': 'a' * 32, 'name': 'En ruta FLEX', 'states': [70], 'service': 'FLEX', 'group': 'Grupo', 'enabled': True}
    cfg = {'sellers': [], 'visitas': {'enabled': False, 'whatsapp_group': 'Grupo visitas'},
           'reportes_por_filtro': options(sameday=True, custom=[report]),
           'app': {'archive_raw': False}, 'reportes': {'create_zip': False}}
    run = RunContext('test', datetime(2026, 1, 1), tmp_path / 'work', dry_run=True)
    (tmp_path / 'raw.csv').write_text('dato simulado')
    monkeypatch.setattr(orchestrator, 'download_all', AsyncMock(return_value={}))
    seen = []
    async def download(cfg, run, logger, **kwargs):
        seen.append((cfg['visitas']['enabled'], kwargs, run.date_slash))
        return SimpleNamespace(status='downloaded', local_file=str(tmp_path / 'raw.csv'), error='')
    monkeypatch.setattr(orchestrator, 'download_visits', download)
    def convert(cfg, run, raw, logger, **kwargs):
        return {'status': 'generated', 'path': str(tmp_path / ('custom.xlsx' if 'service_filter' in kwargs else 'sameday.xlsx'))}
    monkeypatch.setattr(orchestrator, 'convert_visits_csv_to_xlsx', convert)
    sent = AsyncMock(return_value=[]); monkeypatch.setattr(orchestrator, 'send_reports', sent)
    monkeypatch.setattr(orchestrator, '_write_run_summary', lambda *_: None)
    monkeypatch.setattr(orchestrator, '_cleanup_old_archives', lambda *_: None)
    assert orchestrator.run_pipeline(cfg, run, MagicMock(), logging.getLogger(__name__)) == 0
    assert len(seen) == 2 and seen[0][1]['en_ruta_sameday'] is True
    assert seen[0][2] == '01/01/2026'
    assert seen[1][1]['state_ids_override'] == [70] and all(item[0] for item in seen)
    assert sent.await_args.kwargs['visits_path'] is None
    assert sent.await_args.kwargs['filtered_reports'][0]['group'] == 'Grupo'


def test_service_filter_uses_actual_service_column(tmp_path, monkeypatch):
    from app.visitas import portable_excel
    source = tmp_path / 'source.csv'; rows = []
    for guide, service in [('01', 'FLEX'), ('02', 'Same day'), ('03', 'FLEX')]:
        row = [''] * len(EXPECTED_HEADERS)
        row[EXPECTED_HEADERS.index('Nro Guia')] = guide
        row[EXPECTED_HEADERS.index('Servicio')] = service
        rows.append(row)
    with source.open('w', encoding='utf-8', newline='') as f:
        writer = csv.writer(f, delimiter=';'); writer.writerow(EXPECTED_HEADERS); writer.writerows(rows)
    monkeypatch.setattr(portable_excel, 'resolve_path', lambda cfg, key: tmp_path)
    result = convert_visits_csv_to_xlsx_portable({}, RunContext('test', datetime(2026, 1, 1), tmp_path), source,
                                                 logging.getLogger(__name__), service_filter='FLEX')
    ws = load_workbook(result['path'])['VISITAS']
    assert result['rows'] == 2 and [ws.cell(i, 1).value for i in (2, 3)] == ['01', '03']


def test_web_generates_selected_filters_without_visits_or_sameday(tmp_path, monkeypatch):
    from app.reportes import web_service
    from app.web import report_sellers
    cfg = {'visitas': {'enabled': True}, 'whatsapp': {}}
    report = {'id': 'a' * 32, 'name': 'Ruta FLEX', 'states': [70, 117], 'service': 'FLEX', 'enabled': True, 'group': ''}
    monkeypatch.setattr(web_service, 'load_config', lambda: cfg)
    monkeypatch.setattr(report_sellers, 'apply_report_sellers', lambda config: config)
    monkeypatch.setattr(report_sellers, 'filter_options', lambda config: options(custom=[report]))
    monkeypatch.setattr(web_service, 'resolve_path', lambda cfg, key: tmp_path / key)
    monkeypatch.setattr(web_service, 'download_all', AsyncMock(return_value={}))
    monkeypatch.setattr(web_service, '_process_batch_portable', lambda *args: {'reports': {}})
    download = AsyncMock(return_value=SimpleNamespace(status='downloaded', local_file='raw.csv', error=''))
    monkeypatch.setattr(web_service, 'download_visits', download)
    def convert(cfg, run, path, logger, **kwargs):
        assert kwargs['service_filter'] == 'FLEX'
        result = tmp_path / 'Ruta FLEX.xlsx'; result.write_bytes(b'archivo simulado')
        return {'status': 'generated', 'path': str(result)}
    monkeypatch.setattr(web_service, 'convert_visits_csv_to_xlsx_portable', convert)
    result = web_service.generate_reports_and_visits(datetime(2026, 1, 1))
    assert download.await_count == 1
    assert download.await_args.kwargs['state_ids_override'] == [70, 117]
    assert [item['seller'] for item in result['artifacts']] == ['Ruta FLEX', 'TODOS']


def test_web_filter_options_are_saved_separately_from_sellers(monkeypatch):
    from app.web import report_sellers
    saved = {}
    def store(value=None):
        if value is not None: saved['value'] = value
        return saved.get('value')
    monkeypatch.setattr(report_sellers, '_filter_storage', store)
    monkeypatch.setattr(report_sellers, 'load_config', lambda: {'sellers': [], 'visitas': {'enabled': True}})
    monkeypatch.setattr(report_sellers, 'apply_report_sellers', lambda cfg: cfg)
    assert report_sellers.filter_options()['visitas'] is True
    result = report_sellers.save_filter_options(options(sameday=True, custom=[{'name': 'Flex', 'states': [70], 'service': 'FLEX'}]))
    assert not result['visitas'] and result['sameday'] and result['custom'][0]['name'] == 'Flex'
    assert report_sellers.filter_options() == result


def test_web_filter_api_requires_login_and_rejects_invalid_states(monkeypatch):
    import os
    import threading
    from fastapi.testclient import TestClient
    from app.web.security import WebSecuritySettings
    from app.web.server import create_app
    from app.web import report_sellers
    class Manager:
        operation_lock = threading.Lock()
        def start(self): pass
        def stop(self): pass
    saved = {}
    def store(value=None):
        if value is not None: saved['value'] = value
        return saved.get('value')
    monkeypatch.setattr(report_sellers, '_filter_storage', store)
    monkeypatch.setattr(report_sellers, 'load_config', lambda: {'sellers': [], 'visitas': {'enabled': True}})
    monkeypatch.setattr(report_sellers, 'apply_report_sellers', lambda cfg: cfg)
    app = create_app(security=WebSecuritySettings(pin='246810', session_secret='x' * 64), manager=Manager())
    with TestClient(app, base_url='https://testserver') as client:
        assert client.get('/api/report-filters').status_code == 401
        assert client.post('/api/auth/login', json={'pin': '246810'}).status_code == 200
        assert client.get('/api/report-filters').json()['visitas'] is True
        assert client.post('/api/report-filters', json=options(custom=[{'name': 'Ruta', 'states': [99999]}])).status_code == 400
        response = client.post('/api/report-filters', json=options(sameday=True, custom=[{'name': 'Ruta', 'states': [70]}]))
        assert response.status_code == 200 and response.json()['custom'][0]['states'] == [70]


def test_desktop_filter_editor_exposes_states_and_service(monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    from app.gui import report_sellers_dialog as dialog
    global _app
    _app = QApplication.instance() or QApplication([])
    editor = dialog.FilterEditor()
    editor.name.setText('Ruta FLEX'); editor.group.setText('Grupo')
    editor.service.setCurrentIndex(editor.service.findData('FLEX'))
    for i in range(editor.states.count()):
        item = editor.states.item(i)
        if item.data(Qt.UserRole) == 70: item.setCheckState(Qt.Checked)
    report = editor.value()
    assert report['name'] == 'Ruta FLEX' and report['states'] == [70] and report['service'] == 'FLEX'
    editor.close()


def test_mobile_user_can_configure_filtered_report():
    import os
    from pathlib import Path
    from playwright.sync_api import sync_playwright
    browser_path = Path(os.environ.get('SMARTPOST_TEST_CHROMIUM') or '')
    if not browser_path.is_file(): pytest.skip('Falta el navegador de pruebas')
    static = Path('app/web/static'); saved = []
    def respond(route):
        url = route.request.url
        if '/api/session' in url: return route.fulfill(json={'today': '2026-12-07'})
        if '/api/states' in url: return route.fulfill(json={'states': [{'id': 70, 'label': 'En ruta'}]})
        if '/api/report-sellers' in url: return route.fulfill(json={'sellers': []})
        if '/api/report-filters' in url:
            if route.request.method == 'POST':
                saved.append(route.request.post_data_json)
                return route.fulfill(json=saved[-1])
            return route.fulfill(json={'visitas': True, 'sameday': True, 'custom': []})
        name = url.split('/')[-1].split('?')[0] or 'index.html'; path = static / name
        if not path.is_file(): return route.fulfill(status=404)
        mime = 'text/html' if name.endswith('.html') else 'text/javascript' if name.endswith('.js') else 'text/css'
        return route.fulfill(status=200, content_type=mime, body=path.read_bytes())
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, executable_path=str(browser_path))
        page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
        page.route('**/*', respond); page.goto('https://smartpost.test/')
        page.locator('#openReportsBtn').click(); page.locator('#manageSellersBtn').click()
        page.wait_for_function("!document.querySelector('#reportFilterControls').disabled")
        page.locator('#filterVisits').uncheck(); page.locator('#addFilterBtn').click()
        page.locator('#filterName').fill('Ruta FLEX'); page.locator('#filterService').select_option('FLEX')
        page.locator('#filterStates input[value="70"]').check(); page.locator('#filterForm button[type="submit"]').click()
        page.wait_for_function("document.querySelector('#filterRows').textContent.includes('Ruta FLEX')", timeout=5000)
        assert saved[0]['visitas'] is False and saved[0]['sameday'] is True
        assert saved[0]['custom'][0]['states'] == [70] and saved[0]['custom'][0]['service'] == 'FLEX'
        browser.close()
