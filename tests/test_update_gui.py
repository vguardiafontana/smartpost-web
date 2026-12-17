from types import SimpleNamespace
from unittest.mock import MagicMock

from app.gui.main_window import MainWindow, QMessageBox


def test_manual_update_results_are_visible(monkeypatch):
    info = MagicMock()
    warning = MagicMock()
    monkeypatch.setattr(QMessageBox, 'information', info)
    monkeypatch.setattr(QMessageBox, 'warning', warning)
    statusbar = MagicMock()
    window = SimpleNamespace(_update_manual=True, _update_running=True,
                             _pending_update=None, statusBar=lambda: statusbar)
    MainWindow._update_finished(window, 'ready', 'instalador.exe')
    assert window._pending_update == 'instalador.exe'
    assert not window._update_running
    assert 'cerrá smartpost' in info.call_args.args[2].lower()
    assert 'instalación terminada' in info.call_args.args[2].lower()

    window._update_manual = True
    MainWindow._update_finished(window, 'current', '')
    assert 'última versión' in info.call_args.args[2]

    window._update_manual = True
    MainWindow._update_finished(window, 'error', '')
    assert 'conexión' in warning.call_args.args[2]
