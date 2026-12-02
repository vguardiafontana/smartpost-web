import os
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication
from app.gui.etiquetas_page import EtiquetasPage


class EtiquetasUITest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_muestra_cantidad_y_datos_editables(self):
        page = EtiquetasPage()
        self.assertFalse(page.create.isEnabled())
        page.buscado(True, [{'entrada': '123456', 'guia': '123456', 'remito': '99999',
            'cliente': 'Cliente de prueba', 'domicilio': 'Calle ejemplo 42', 'provincia': 'Provincia',
            'localidad': 'Localidad', 'codigo_postal': '1000'}], '')
        self.assertEqual(page.table.rowCount(), 1)
        self.assertEqual(page.table.item(0, 3).text(), '1')
        self.assertEqual(page.table.item(0, 5).text(), 'Calle ejemplo')
        self.assertEqual(page.table.item(0, 6).text(), '42')
        page.table.item(0, 3).setText('3')
        self.assertEqual(page.table.item(0, 3).text(), '3')
