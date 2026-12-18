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
                             _pending_update=None, _update_dialog=None, update_btn=MagicMock(), statusBar=lambda: statusbar)
    window._update_manual = True
    MainWindow._update_finished(window, 'current', '')
    assert 'última versión' in info.call_args.args[2]

    window._update_manual = True
    MainWindow._update_finished(window, 'error', '')
    assert 'conexión' in warning.call_args.args[2]

def test_restart_offered_only_after_installation(monkeypatch):
    from PySide6.QtWidgets import QApplication, QMainWindow, QPushButton
    from pathlib import Path
    from app.gui import main_window
    from app.core import desktop_update
    global _app
    _app = QApplication.instance() or QApplication([])
    class Window(QMainWindow):
        _update_progress = MainWindow._update_progress
        _update_finished = MainWindow._update_finished
        _restart_now = MainWindow._restart_now
    window = Window()
    window._pending_update = window.restart_target = None
    window._update_running = False
    window._available_update = {'version': '3.1.0.50'}
    window.update_btn = QPushButton()
    window._update_signals = main_window.UpdateSignals(window)
    window._update_signals.finished.connect(window._update_finished)
    window._update_signals.progress.connect(window._update_progress)
    monkeypatch.setattr(desktop_update, 'installed_version', lambda: '3.1.0.49')
    def install(current, release, progress):
        progress(96, 'Comprobando el arranque')
        assert window._restart_btn.isHidden() and window._update_bar.value() == 96
        return Path('SmartPost.exe')
    monkeypatch.setattr(desktop_update, 'install_update', install)
    monkeypatch.setattr(main_window.threading, 'Thread', lambda target, **kw: SimpleNamespace(start=target))
    MainWindow._download_update(window)
    assert window._update_bar.value() == 100 and not window._restart_btn.isHidden()
    window._later_btn.click()
    assert window.restart_target is None and window._update_dialog.isHidden()
    MainWindow._check_for_update(window, True)
    window._restart_btn.click()
    assert window.restart_target == Path('SmartPost.exe')


def test_automatic_alert_can_be_deferred_and_accepted_manually(monkeypatch):
    from app.gui import main_window
    prompt = MagicMock()
    download, later = object(), object()
    prompt.addButton.side_effect = [download, later, download, later]
    prompt.clickedButton.side_effect = [later, download]
    dialog = MagicMock(return_value=prompt)
    monkeypatch.setattr(main_window, 'QMessageBox', dialog)
    window = SimpleNamespace(_update_manual=False, _update_running=True, _update_prompted=None,
                             statusBar=MagicMock(), _download_update=MagicMock())
    release = '{"version": "3.1.0.50"}'
    MainWindow._update_finished(window, 'available', release)
    MainWindow._update_finished(window, 'available', release)
    assert prompt.exec.call_count == 1
    window._download_update.assert_not_called()
    window._update_manual = True
    MainWindow._update_finished(window, 'available', release)
    window._download_update.assert_called_once()
