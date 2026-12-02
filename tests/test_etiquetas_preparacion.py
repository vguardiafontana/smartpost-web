import unittest

from app.etiquetas.preparacion import datos_faltantes, preparar_remitos
from app.etiquetas.resultado import GuardadoSinConfirmar, guia_guardada


class EtiquetasPreparacionTest(unittest.TestCase):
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
