"""Prueba local de formulario y PNG; no conecta con Epresis."""
import os
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs
from unittest.mock import AsyncMock, patch

from app.etiquetas.service import _crear_una


@unittest.skipUnless(os.environ.get('SMARTPOST_TEST_CHROMIUM'), 'Chromium de prueba no configurado')
class EtiquetasBrowserTest(unittest.IsolatedAsyncioTestCase):
    async def test_creacion_simulada_y_png(self):
        from playwright.async_api import async_playwright
        html = '''<meta name="csrf-token" content="simulado"><form>
        <select name="cliente_id" onchange="document.querySelector('[name=sender_cp]').value='1019'"><option value="">Cliente</option></select>
        <input name="sender_cp"><input name="rto_cliente"><input name="apellido_nombre"><input name="calle">
        <input name="altura"><input name="piso"><input name="dpto"><input name="provincia"><input name="localidad">
        <input name="cp"><input name="celular"><input name="email"><input name="empresa"><input name="tipo_doc">
        <input name="documento"><input name="cuit"><input name="other_info"><select name="servicio_id"><option value="10">FLEX</option></select>
        <input name="bulto[]" value="0"><input name="peso[]" value="0"><input name="bultos_reales">
        <input name="total_bultos"><input name="total_peso"><input name="precio[]"><input name="peso_final[]">
        <input name="flete"><input name="seguro"><input name="totalFlete">
        <button type="button" onclick="fetch('/guias/store_multiitems',{method:'POST',body:new URLSearchParams(new FormData(document.querySelector('form')))})">GUARDAR</button></form>'''
        label = '''<body><div style="width:260px;height:380px;border:1px solid black">
        REMITENTE<br>DESTINATARIO<br><svg width="160" height="50"><text x="0" y="20">12345</text></svg><canvas width="80" height="80"></canvas></div></body>'''
        async with async_playwright() as p:
            browser = await p.chromium.launch(executable_path=os.environ['SMARTPOST_TEST_CHROMIUM'])
            context = await browser.new_context(device_scale_factor=2)
            requests = []
            async def route_handler(route):
                url = route.request.url
                if '/guias/nueva-guia-v2' in url:
                    await route.fulfill(status=200, content_type='text/html', body=html)
                elif '/guias/calcularImporteOnLine' in url:
                    requests.append(('calculo', parse_qs(route.request.post_data or '')))
                    data = {'status': '1', 'message': {'status': 'ok', 'retiro_bultos': 1,
                        'retiro_peso': 1, 'retiro_precio': 2500, 'importe_seguro': 0,
                        'importe_total_flete': 2500, 'productos_finales': [
                            {'bultos': '1', 'peso': '1', 'valor_item': 2500, 'peso_mayor': '1'}]}}
                    await route.fulfill(status=200, content_type='application/json', body=json.dumps(data))
                elif '/guias/store_multiitems' in url:
                    requests.append(('guardar', parse_qs(route.request.post_data or '')))
                    await route.fulfill(status=200, content_type='application/json', body='{"status":"1","guia":12345}')
                elif '/guias/remito/imprimir-guia' in url:
                    await route.fulfill(status=200, content_type='text/html', body=label)
                else:
                    await route.fulfill(status=404)
            await context.route('**/*', route_handler)
            page = await context.new_page()
            pedido = {'cliente_id': '1', 'cliente': 'Cliente prueba', 'destinatario': 'Persona prueba',
                      'calle': 'Calle prueba', 'altura': '1420', 'provincia': 'Provincia',
                      'localidad': 'Localidad', 'codigo_postal': '1759'}
            with tempfile.TemporaryDirectory() as folder, \
                 patch('app.etiquetas.service.remito_existe', new=AsyncMock(return_value=False)), \
                 patch('app.etiquetas.service.seleccionar_flex', new=AsyncMock(return_value=('1010', '10'))):
                result = await _crear_una(page, context, SimpleNamespace(),
                    {'base_url': 'https://example.invalid', 'request_timeout_ms': 5000},
                    pedido, '123456-01', folder, lambda _: None)
                self.assertEqual(result['guia'], '12345')
                self.assertTrue(Path(result['png']).read_bytes().startswith(b'\x89PNG\r\n\x1a\n'))
                self.assertEqual([name for name, _ in requests], ['calculo', 'guardar'])
                self.assertEqual(requests[0][1]['bulto[]'], ['1'])
                self.assertEqual(requests[0][1]['peso[]'], ['1'])
                self.assertEqual(requests[0][1]['_token'], ['simulado'])
                self.assertEqual(requests[1][1]['precio[]'], ['2500'])
                self.assertEqual(requests[1][1]['totalFlete'], ['2500'])
                self.assertEqual(requests[1][1]['altura'], ['1420'])
                saved = []
                with patch('app.etiquetas.service.capturar_png', new=AsyncMock(side_effect=RuntimeError('Error de imagen'))):
                    fallback = await _crear_una(page, context, SimpleNamespace(),
                        {'base_url': 'https://example.invalid', 'request_timeout_ms': 5000},
                        {**pedido, 'altura': '0'}, '123456-02', folder, lambda _: None, saved.append)
                self.assertEqual(requests[-1][1]['altura'], ['0'])
                self.assertEqual(saved[0]['guia'], '12345')
                self.assertEqual(fallback['png'], '')
                self.assertIn('Error de imagen', fallback['png_error'])
                self.assertIn('guia_id=12345', fallback['url'])
            await browser.close()

    async def test_duplicado_no_abre_el_formulario(self):
        page = SimpleNamespace(goto=AsyncMock())
        with patch('app.etiquetas.service.remito_existe', new=AsyncMock(return_value=True)):
            from app.etiquetas.service import ErrorEtiqueta
            with self.assertRaisesRegex(ErrorEtiqueta, 'ya existe'):
                await _crear_una(page, None, None, {'base_url': 'https://example.invalid'}, {},
                                 '123456-01', '.', lambda _: None)
        page.goto.assert_not_awaited()

    async def test_web_recupera_png_existente_sin_guardar_otra_guia(self):
        page = SimpleNamespace(goto=AsyncMock())
        created = []
        with patch('app.etiquetas.service.remito_existe', new=AsyncMock(return_value='42')), \
             patch('app.etiquetas.service.capturar_png', new=AsyncMock(return_value=Path('etiqueta_42.png'))):
            result = await _crear_una(page, None, None, {'base_url': 'https://example.invalid'}, {},
                                     '123-01', '.', lambda _: None, created.append, reutilizar=True)
        page.goto.assert_not_awaited()
        self.assertTrue(result['existente'])
        self.assertEqual(result['png'], 'etiqueta_42.png')
        self.assertEqual(created[0]['guia'], '42')
