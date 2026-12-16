import time

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

_app = None


def test_distribuidor_habilita_envio_y_usa_el_numero_editado(monkeypatch):
    global _app
    _app = QApplication.instance() or QApplication([])
    import app.gui.distribuidor_page as module
    captured = []

    class FakeSender(QObject):
        progress = Signal(int, object)
        finished = Signal(bool, str)

        def __init__(self, drafts, account, parent=None):
            super().__init__(parent)
            captured.extend(drafts)

        def run(self):
            self.progress.emit(0, {'status': 'sent'})
            self.finished.emit(True, '')

    monkeypatch.setattr(module, 'SendWorker', FakeSender)
    page = module.DistribuidorPage()
    assert not page.send.isEnabled()
    page.search_done([{'name': 'Chofer ejemplo', 'dni': '30123456', 'phone': ''}], '')
    page.message.setPlainText('Mensaje de prueba')
    assert not page.send.isEnabled()
    page.phone.setText('1123456789')
    assert page.send.isEnabled()
    page.send_message()
    for _ in range(100):
        _app.processEvents()
        if page.thread is None:
            break
        time.sleep(.01)
    assert captured[0]['telefono'] == '+5491123456789'
    assert captured[0]['texto'] == 'Mensaje de prueba'
    assert page.status.text() == 'Mensaje enviado.'
    assert not page.send.isEnabled()


def test_distribuidor_varios_resultados_requiere_eleccion():
    global _app
    _app = QApplication.instance() or QApplication([])
    from app.gui.distribuidor_page import DistribuidorPage
    page = DistribuidorPage()
    page.search_done([{'name': 'Uno', 'dni': '1', 'phone': '1123456789'},
                      {'name': 'Dos', 'dni': '2', 'phone': '1123456789'}], '')
    page.message.setPlainText('Hola')
    assert not page.send.isEnabled()
    page.results.setCurrentIndex(1)
    assert page.send.isEnabled()


def test_numeros_distintos_permiten_cambiar_y_muestran_origen():
    global _app
    _app = QApplication.instance() or QApplication([])
    from app.gui.distribuidor_page import DistribuidorPage
    page = DistribuidorPage()
    page.search_done([{'name': 'Ejemplo', 'dni': '30123456', 'phone': '011 15 2345 6789',
        'phone_options': [{'numero': '011 15 2345 6789', 'origen': 'Teléfono · padrón de Epresis'},
                          {'numero': '011 15 3456 7890', 'origen': 'Celular · padrón de Epresis'}]}], '')
    page.message.setPlainText('Hola')
    assert page.send.isEnabled()
    assert page.phone_choice.currentIndex() == 1
    assert 'Teléfono' in page.phone_choice.itemText(1)
    assert 'Celular' in page.phone_choice.itemText(2)
    page.phone_choice.setCurrentIndex(2)
    assert page.phone.text() == '011 15 3456 7890'
    assert page.send.isEnabled()
