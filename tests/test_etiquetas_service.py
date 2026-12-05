import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.etiquetas.service import ErrorEtiqueta, calcular_importe, remito_existe, seleccionar_flex, url_etiqueta


def respuesta(data, status=200):
    return SimpleNamespace(ok=status == 200, status=status, json=AsyncMock(return_value=data))


class ServiciosTest(unittest.IsolatedAsyncioTestCase):
    async def test_calculo_incompleto_no_se_aplica(self):
        page = SimpleNamespace(evaluate=AsyncMock(return_value={'status': 200, 'text': '{"status":"1","message":{}}'}))
        with self.assertRaisesRegex(ErrorEtiqueta, 'No se guardó la guía'):
            await calcular_importe(page, 5000)
        self.assertEqual(page.evaluate.await_count, 1)

    async def test_calculo_muestra_error_de_epresis_sin_guardar(self):
        page = SimpleNamespace(evaluate=AsyncMock(return_value={
            'status': 200, 'text': '{"status":"0","message":"Servicio no disponible"}'}))
        with self.assertRaisesRegex(ErrorEtiqueta, 'Servicio no disponible.*No se guardó la guía'):
            await calcular_importe(page, 5000)
        self.assertEqual(page.evaluate.await_count, 1)

    async def test_usa_1010_solo_si_no_hay_flex_en_origen(self):
        post = AsyncMock(side_effect=[respuesta([]), respuesta([{'id': 10, 'descripcion': 'FLEX'}])])
        cp, servicio = await seleccionar_flex(SimpleNamespace(request=SimpleNamespace(post=post)),
            'https://example.invalid', 'https://example.invalid/guias/nueva-guia-v2', 'token-falso', '1', '1019', '1759', 5000)
        self.assertEqual((cp, servicio), ('1010', '10'))
        self.assertEqual([call.kwargs['form']['sender_cp'] for call in post.await_args_list], ['1019', '1010'])
        self.assertTrue(all(call.kwargs['form']['comprador_cp'] == '1759' for call in post.await_args_list))

    async def test_si_hay_flex_no_cambia_el_origen(self):
        post = AsyncMock(return_value=respuesta([{'id': 10, 'descripcion': 'FLEX'}]))
        cp, _ = await seleccionar_flex(SimpleNamespace(request=SimpleNamespace(post=post)),
            'https://example.invalid', 'https://example.invalid', 'token-falso', '1', '1019', '1759', 5000)
        self.assertEqual(cp, '1019')
        self.assertEqual(post.await_count, 1)

    async def test_error_http_no_se_confunde_con_falta_de_flex(self):
        post = AsyncMock(return_value=respuesta(None, 500))
        with self.assertRaisesRegex(ErrorEtiqueta, 'HTTP 500'):
            await seleccionar_flex(SimpleNamespace(request=SimpleNamespace(post=post)),
                'https://example.invalid', 'https://example.invalid', 'token-falso', '1', '1019', '1759', 5000)
        self.assertEqual(post.await_count, 1)

    async def test_flex_no_disponible_tampoco_con_1010(self):
        post = AsyncMock(side_effect=[respuesta([]), respuesta([])])
        with self.assertRaisesRegex(ErrorEtiqueta, '1010'):
            await seleccionar_flex(SimpleNamespace(request=SimpleNamespace(post=post)),
                'https://example.invalid', 'https://example.invalid', 'token-falso', '1', '1019', '1759', 5000)
        self.assertEqual(post.await_count, 2)

    async def test_remito_duplicado_y_respuesta_ambigua(self):
        post = AsyncMock(return_value=respuesta({}))
        api = SimpleNamespace(request=SimpleNamespace(post=post), csrf='token-falso',
            settings={'filter_path': '/guias/filter', 'request_timeout_ms': 5000},
            referer='https://example.invalid', _url=lambda path: 'https://example.invalid' + path,
            _json_response=AsyncMock(return_value={'rows': [{'remito': '123-01'}], 'total': 1}))
        self.assertTrue(await remito_existe(api, '123-01'))
        api._json_response.return_value = {'rows': [{'id': 1}], 'total': 1}
        with self.assertRaisesRegex(ErrorEtiqueta, 'No pude verificar'):
            await remito_existe(api, '123-01')

    async def test_fila_incompleta_usa_buscador_especifico_de_remitos(self):
        post = AsyncMock(return_value=respuesta({}))
        api = SimpleNamespace(request=SimpleNamespace(post=post), csrf='token-falso',
            settings={'filter_path': '/guias/filter', 'request_timeout_ms': 5000},
            referer='https://example.invalid', _url=lambda path: 'https://example.invalid' + path,
            _json_response=AsyncMock(side_effect=[{'rows': [{'id': 1}], 'total': 1}, [{'id': 2, 'remito': '123-01'}]]))
        self.assertTrue(await remito_existe(api, '123-01'))
        self.assertTrue(post.await_args_list[-1].args[0].endswith('/tracker/searchByRemitoCliente'))

    async def test_fila_incompleta_confirma_disponible_con_buscador(self):
        post = AsyncMock(return_value=respuesta({}))
        api = SimpleNamespace(request=SimpleNamespace(post=post), csrf='token-falso',
            settings={'filter_path': '/guias/filter', 'request_timeout_ms': 5000},
            referer='https://example.invalid', _url=lambda path: 'https://example.invalid' + path,
            _json_response=AsyncMock(side_effect=[{'rows': [{'id': 1}], 'total': 1}, []]))
        self.assertFalse(await remito_existe(api, '123-01'))

    async def test_reutiliza_solo_una_guia_del_remito_exacto(self):
        post = AsyncMock(return_value=respuesta({}))
        rows = [{'id': 999, 'remito': '123-010'}, {'id': 42, 'remito': '123-01'}]
        api = SimpleNamespace(request=SimpleNamespace(post=post), csrf='token-falso',
            settings={'filter_path': '/guias/filter', 'request_timeout_ms': 5000},
            referer='https://example.invalid', _url=lambda path: 'https://example.invalid' + path,
            _json_response=AsyncMock(return_value={'rows': rows, 'total': 2}))
        self.assertEqual(await remito_existe(api, '123-01', devolver_guia=True), '42')
        rows.append({'id': 43, 'remito': '123-01'})
        with self.assertRaisesRegex(ErrorEtiqueta, 'más de una guía'):
            await remito_existe(api, '123-01', devolver_guia=True)

    def test_link_etiquetas_multiples_con_todos_los_numeros(self):
        from app.etiquetas.service import url_etiquetas
        self.assertEqual(url_etiquetas('https://example.invalid', ['123', '456']),
            'https://example.invalid/guias/remito/imprimir-guia?url=ETIQUETA_FLEX_19x10&guia_id=123,456')

    def test_url_usa_id_de_guia(self):
        self.assertEqual(url_etiqueta('https://example.invalid/', '12345'),
            'https://example.invalid/guias/remito/imprimir-guia?url=ETIQUETA_100X150_SIMPLE_HTML&guia_id=12345')
        with self.assertRaises(ValueError):
            url_etiqueta('https://example.invalid', '../')
