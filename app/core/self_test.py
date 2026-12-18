"""Offline validation for the self-contained Windows installer."""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
import traceback
from pathlib import Path


def run_self_test(report_path: str) -> int:
    report = Path(report_path).resolve()
    result = {'ok': False, 'checks': {}}
    try:
        with tempfile.TemporaryDirectory(prefix='smartpost-self-test-') as temporary:
            os.environ['SMARTPOST_DATA_DIR'] = temporary
            os.environ['QT_QPA_PLATFORM'] = 'offscreen'
            from app.core.runtime_paths import configure_bundled_playwright, resource_path, chromium_options
            configure_bundled_playwright()
            from app.core.config import load_config, save_config, resolve_path
            from app.core.utils import sha256_file
            cfg = load_config()
            for key in ('prompt', 'template'):
                assert sha256_file(resolve_path(cfg, key)) == cfg['app'][key + '_sha256'], key
            result['checks']['resources'] = True
            cfg['app']['first_run_complete'] = True
            save_config(cfg)
            from PySide6.QtWidgets import QApplication
            from app.gui.main_window import MainWindow
            from app.delivery.unarchive_all import unarchive_all
            import openpyxl
            import xlrd
            # Comprobar el motor local real dentro del instalador, sin Office ni red.
            from app.reportes.portable_report import write_report_portable
            from app.procesamiento.rules import EXPECTED_HEADERS
            row = dict.fromkeys(EXPECTED_HEADERS)
            row.update({'Nro Guia': 123, 'Remito': '000123', 'Estado': 'EN RUTA PARA SU ENTREGA'})
            output = Path(temporary) / 'reporte-prueba.xlsx'
            write_report_portable(resolve_path(cfg, 'template'), output, [row], 'PRUEBA', {}, cache_results=True)
            workbook = openpyxl.load_workbook(output, read_only=True, data_only=True)
            try:
                assert workbook['REPORTE']['G2'].value == '000123'
            finally:
                workbook.close()
            result['checks']['offline_xlsx'] = True
            import keyring
            app = QApplication.instance() or QApplication([])
            window = MainWindow()
            app.processEvents()
            assert window.archive_toggle_btn.text() == 'Archivar / desarchivar'
            assert window.cambio_estado_v2_page.date_edit.calendarPopup()
            assert window.stack.indexOf(window.cambio_estado_page) >= 0
            assert window.stack.indexOf(window.mensajes_choferes_page) >= 0
            assert window.stack.indexOf(window.distribuidor_page) >= 0
            assert window.stack.indexOf(window.etiquetas_page) >= 0
            from app.mensajes_choferes.service import DEFAULT_TEMPLATES
            selector = window.mensajes_choferes_page.templates
            assert [selector.itemText(i) for i in range(selector.count())] == [
                template['nombre'] for template in DEFAULT_TEMPLATES
            ], 'El selector de mensajes no muestra todas las plantillas predeterminadas'
            assert window.sellers_btn.text() == 'Administrar sellers'
            from app.gui.report_sellers_dialog import ReportSellersDialog
            sellers_dialog = ReportSellersDialog(window)
            from app.reportes.desktop_sellers import apply_desktop_sellers
            assert sellers_dialog.table.rowCount() == len(apply_desktop_sellers(cfg)['sellers'])
            sellers_dialog.close()
            assert window.denuncias_page.messages_btn.text() == 'Ver mensajes'
            assert window.denuncias_page.downloads_btn.text() == 'Ver denuncias descargadas'
            from app.gui.denuncias_messages_dialog import DenunciasMessagesDialog
            messages = DenunciasMessagesDialog({'filename': 'PRUEBA.pdf', 'sellers': [{'seller': 'PRUEBA', 'message': 'Mensaje de prueba'}]})
            assert messages.sellers.currentText() == 'PRUEBA'
            messages.close()
            assert not window.windowIcon().isNull()
            assert resource_path('assets/fonts/InterVariable.ttf').is_file()
            assert resource_path('assets/icons/home.svg').is_file()
            assert callable(unarchive_all)
            window.close()
            app.processEvents()
            result['checks']['desktop_modules'] = True
            result['checks']['qt_plugins'] = True
            from playwright.async_api import async_playwright
            async def browser_check():
                async with async_playwright() as p:
                    browser = await p.chromium.launch(headless=True, **chromium_options())
                    try:
                        page = await browser.new_page()
                        await page.route('**/*', lambda route: route.abort())
                        await page.set_content('<h1>SmartPost offline test</h1>')
                        assert await page.locator('h1').inner_text() == 'SmartPost offline test'
                    finally:
                        await browser.close()
            asyncio.run(browser_check())
            result['checks']['bundled_chromium'] = True
            from app.delivery.baileys_engine import BaileysEngine, cerrar_puente

            async def bridge_check():
                engine = BaileysEngine(cfg, fake=True)
                client = await engine._client()
                assert (await engine.estado()).estado == "sin_vincular"
                assert (await engine.vincular(timeout_s=5)).estado == "vinculado"
                cerrar_puente()
                assert client.process.poll() == 0

            try:
                asyncio.run(bridge_check())
            finally:
                cerrar_puente()
            result['checks']['bundled_whatsapp_bridge'] = True
            result['ok'] = True
    except Exception:
        result['error'] = traceback.format_exc()
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(json.dumps(result, indent=2), encoding='utf-8')
    return 0 if result['ok'] else 1
