"""Prueba local de formulario y PNG; no conecta con Epresis."""
import os
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs
from unittest.mock import AsyncMock, patch

from app.etiquetas.service import ErrorEtiqueta, _crear_una, _guardar_guia


@unittest.skipUnless(os.environ.get('SMARTPOST_TEST_CHROMIUM'), 'Chromium de prueba no configurado')
class EtiquetasBrowserTest(unittest.IsolatedAsyncioTestCase):
    async def test_guardado_sin_numero_recupera_la_guia_sin_reenviar_el_formulario(self):
        from playwright.async_api import async_playwright

        base = 'https://example.invalid'
        remito = '123-01'
        saves = []
        async with async_playwright() as p:
            browser = await p.chromium.launch(executable_path=os.environ['SMARTPOST_TEST_CHROMIUM'])
            page = await browser.new_page()

            async def epresis(route):
                if route.request.method == 'POST':
                    saves.append(route.request.post_data)
                    await route.fulfill(json={'status': 1})
                else:
                    await route.fulfill(content_type='text/html; charset=utf-8', body='''
                        <form action="/guias/store_multiitems/" method="POST">
                            <input name="calle" required>
                            <input name="rto_cliente" value="123-01">
                            <button>Guardar guía</button>
                        </form>''')

            await page.route('**/*', epresis)
            await page.goto(base)
            with patch('app.etiquetas.service.remito_existe', new=AsyncMock(return_value='987')) as lookup:
                with self.assertRaisesRegex(ErrorEtiqueta, 'calle.*No se envió'):
                    await _guardar_guia(page, None, base, remito, 3000, lambda _: None)
                self.assertEqual(saves, [])
                lookup.assert_not_awaited()
                await page.locator('[name=calle]').fill('Calle de prueba')
                guide = await _guardar_guia(page, None, base, remito, 3000, lambda _: None, token='simulado')
                self.assertEqual(guide, '987')
                self.assertEqual(len(saves), 1)
                self.assertEqual(parse_qs(saves[0])['_token'], ['simulado'])
                lookup.assert_awaited_once_with(None, remito, devolver_guia=True)
            await browser.close()

    async def test_guardado_rechazado_muestra_el_motivo(self):
        from playwright.async_api import async_playwright

        base = 'https://example.invalid'
        async with async_playwright() as p:
            browser = await p.chromium.launch(executable_path=os.environ['SMARTPOST_TEST_CHROMIUM'])
            page = await browser.new_page()
            await page.route('**/guias/store_multiitems', lambda route: route.fulfill(
                status=422, json={'message': 'Error de validación', 'errors': {'cp': ['Código postal no válido']}}))
            await page.route(base + '/', lambda route: route.fulfill(content_type='text/html', body='''
                <button onclick="fetch('/guias/store_multiitems', {method:'POST'})">Guardar</button>'''))
            await page.goto(base)
            with patch('app.etiquetas.service.remito_existe', new=AsyncMock()) as lookup:
                with self.assertRaisesRegex(ErrorEtiqueta, 'Código postal no válido'):
                    await _guardar_guia(page, None, base, '123-01', 3000, lambda _: None)
                await page.set_content('<button onclick="alert(\'Seleccioná el servicio\')">Guardar</button>')
                with self.assertRaisesRegex(ErrorEtiqueta, 'No se detectó.*Seleccioná el servicio'):
                    await _guardar_guia(page, None, base, '123-01', 500, lambda _: None)
                lookup.assert_not_awaited()
            await browser.close()

    async def test_creacion_simulada_y_png(self):
        from playwright.async_api import async_playwright
        html = '''<meta name="csrf-token" content="simulado">
        <form id="otro"><input name="cp" value="0000"><button type="button">Guardar</button></form>
        <form id="frm2"><input name="adicional[]" value="valor-simulado"></form>
        <form id="formulario" action="/coberturas/save">
        <select name="cliente_id" onchange="document.querySelector('[name=sender_cp]').value='1019'"><option value="">Cliente</option></select>
        <input name="sender_cp"><input name="rto_cliente"><input name="apellido_nombre"><input name="calle">
        <input name="altura"><input name="piso"><input name="dpto"><input name="provincia"><input name="localidad">
        <input name="cp"><input name="celular"><input name="email"><input name="empresa"><input name="tipo_doc">
        <input name="documento"><input name="cuit"><input name="other_info"><select name="servicio_id"><option value="10">FLEX</option></select>
        <div hidden><input name="obs1"><input name="datosenvios_observaciones"></div>
        <input name="bulto[]" value="0"><input name="peso[]" value="0"><input name="bultos_reales">
        <input name="total_bultos"><input name="total_peso"><input name="precio[]"><input name="peso_final[]">
        <input name="flete"><input name="seguro"><input name="totalFlete">
        <button id="save-button" type="button" onclick="fetch('/guias/store_multiitems',{method:'POST',body:new URLSearchParams(new FormData(this.form))})">GUARDAR</button></form>'''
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
                      'localidad': 'Localidad', 'codigo_postal': '1759', 'destino_obs1': 'Tocar timbre',
                      'envio_observaciones': 'Pedido creado desde mercadoflex. Api v2 pantalla\nDejar en recepción'}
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
                self.assertEqual(requests[0][1]['adicional[]'], ['valor-simulado'])
                self.assertEqual(requests[0][1]['cp'], ['1759'])
                self.assertEqual(requests[1][1]['precio[]'], ['2500'])
                self.assertEqual(requests[1][1]['totalFlete'], ['2500'])
                self.assertEqual(requests[1][1]['altura'], ['1420'])
                self.assertEqual(requests[1][1]['obs1'], ['Tocar timbre'])
                self.assertEqual(requests[1][1]['datosenvios_observaciones'], ['Dejar en recepción'])
                self.assertEqual(requests[1][1]['localidad'], ['Localidad'])
                self.assertEqual(requests[1][1]['cp'], ['1759'])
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
