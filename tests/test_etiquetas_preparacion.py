import unittest

from app.etiquetas.preparacion import datos_faltantes, observaciones_para_etiqueta, preparar_remitos
from app.etiquetas.resultado import GuardadoSinConfirmar, guia_guardada
from app.busqueda_guias.service import _details_from_row, _label_buyer_columns, _label_details


class EtiquetasPreparacionTest(unittest.TestCase):
    def test_no_imprime_el_aviso_interno_de_importacion(self):
        self.assertEqual(observaciones_para_etiqueta('Pedido creado desde Mercado Flex API'), '')
        self.assertEqual(
            observaciones_para_etiqueta('Pedido creado desde mercadoflex. Api v2 pantalla. Tocar timbre'),
            'Tocar timbre',
        )
        self.assertEqual(observaciones_para_etiqueta('Consultar al destinatario por Mercado Flex'),
                         'Consultar al destinatario por Mercado Flex')

    def test_datos_del_comprador_en_grilla_plana(self):
        row = {
            'cliente_id': 11, 'cliente': 'Cliente de prueba', 'remito': '341',
            'comprador_apellido_nombre': 'Persona de prueba', 'comprador_calle': 'Calle 2',
            'comprador_altura': '137', 'comprador_provincia': 'Buenos Aires',
            'comprador_localidad': 'La Matanza', 'comprador_cp': '1759',
            'comprador_celular': '1123456789', 'comprador_email': 'prueba@example.invalid',
            'rem_cp': '1019', 'domicilio': 'Calle 2 137',
        }
        result = _details_from_row(row, '123', for_labels=True)
        _label_buyer_columns(result, row)
        result = _label_details(result, {})
        self.assertEqual(result['codigo_postal'], '1759')
        self.assertEqual(result['destinatario'], 'Persona de prueba')
        self.assertEqual((result['calle'], result['altura']), ('Calle 2', '137'))
        self.assertEqual(result['email'], 'prueba@example.invalid')

    def test_sufijos_y_duplicado_no_cambia_el_numero(self):
        resultado = preparar_remitos('12345', 3, {'12345-01'})
        self.assertEqual([item.remito for item in resultado], ['12345-01', '12345-02', '12345-03'])
        self.assertEqual([item.existente for item in resultado], [True, False, False])

    def test_faltantes_y_cantidad(self):
        self.assertIn('Dirección', datos_faltantes({'cliente': 'Ejemplo', 'remito': '12345'}))
        with self.assertRaises(ValueError):
            preparar_remitos('12345', 0, set())
        with self.assertRaises(ValueError):
            preparar_remitos('', 1, set())

    def test_guardado_requiere_confirmacion_y_numero(self):
        self.assertEqual(guia_guardada({'status': '1', 'guia': 12345}), '12345')
        for respuesta in (None, {}, {'status': '1'}, {'status': '0', 'guia': 12345},
                          {'status': '1', 'guia': True}):
            with self.assertRaises(GuardadoSinConfirmar):
                guia_guardada(respuesta)


if __name__ == '__main__':
    unittest.main()
