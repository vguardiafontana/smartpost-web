import pytest
import time

_app = None


def test_desktop_agregar_estados_y_bloquear_conflictos(monkeypatch):
    from PySide6.QtWidgets import QApplication
    from app.gui import cambio_estado_v2_page as module
    global _app
    _app = QApplication.instance() or QApplication([])
    warnings = []
    monkeypatch.setattr(module.QMessageBox, 'warning', lambda *args: warnings.append(args[2]))
    page = module.CambioEstadoV2Page()
    page.bulk_input.setPlainText('12345')
    page.state_combo.setCurrentIndex(page.state_combo.findData(70))
    page._add_group()
    _, combo, text = page.extra_groups[0]
    combo.setCurrentIndex(combo.findData(117)); text.setPlainText('12345')
    page._change()
    assert 'más de un estado' in warnings[0]
    assert page.thread is None
    page._clear()
    assert not page.extra_groups
    page.close()


def test_desktop_inicia_un_worker_con_los_dos_estados(monkeypatch):
    from PySide6.QtCore import QObject, Signal
    from PySide6.QtWidgets import QApplication
    from app.gui import cambio_estado_v2_page as module
    global _app
    _app = QApplication.instance() or QApplication([])
    received = []
    class FakeWorker(QObject):
        log_line = Signal(str)
        finished = Signal(bool, object, str)
        def __init__(self, identifiers, state_id, selected_date, *, groups):
            super().__init__(); received.append((identifiers, groups))
        def run(self):
            self.finished.emit(True, [], '')
    monkeypatch.setattr(module, 'CambioEstadoV2Worker', FakeWorker)
    monkeypatch.setattr(module.QMessageBox, 'question', lambda *_: module.QMessageBox.Yes)
    monkeypatch.setattr(module.QMessageBox, 'information', lambda *_: None)
    page = module.CambioEstadoV2Page()
    page.bulk_input.setPlainText('12345'); page.state_combo.setCurrentIndex(page.state_combo.findData(70))
    page._add_group(); _, combo, text = page.extra_groups[0]
    combo.setCurrentIndex(combo.findData(117)); text.setPlainText('23456')
    page._change()
    for _ in range(200):
        _app.processEvents()
        if page.thread is None: break
        time.sleep(.005)
    assert page.thread is None
    assert received[0][1] == [{'identifiers': ['12345'], 'state_id': 70}, {'identifiers': ['23456'], 'state_id': 117}]
    page.close()
