from __future__ import annotations

import os
import sys
from pathlib import Path

from app.core.runtime_paths import configure_bundled_playwright, ensure_data_dirs, resource_path


def main() -> int:
    if len(sys.argv) == 3 and sys.argv[1] == "--self-test":
        from app.core.self_test import run_self_test
        return run_self_test(sys.argv[2])
    if len(sys.argv) == 2 and sys.argv[1] == '--limpiar-componentes-antiguos':
        from app.core.runtime_paths import is_frozen
        if is_frozen():
            from app.core.bundle_cleanup import clean_old_components
            clean_old_components(Path(sys.executable).resolve().parent)
        return 0
    if len(sys.argv) == 3 and sys.argv[1] == "--importar-configuracion-inicial":
        from app.core.config_transfer import seed_install
        from app.core.runtime_paths import data_root

        try:
            seed_install(Path(sys.argv[2]), data_root())
        except (OSError, ValueError, RuntimeError, TypeError, KeyError, AttributeError):
            return 2
        return 0
    from app.core.desktop_update import installed_version, active_executable, install_root, launch_version
    version = installed_version()
    if version:
        target = active_executable(install_root(), version)
        if target:
            try:
                launch_version(target)
                return 0
            except OSError:
                pass  # El cliente base sigue disponible si Windows impide abrir la nueva versión.
    from app.core.config import ensure_user_config
    configure_bundled_playwright()
    pilot_warning = False
    pilot_source = os.environ.get("SMARTPOST_PILOT_SOURCE_DIR")
    if pilot_source:
        from app.core.config_transfer import seed_pilot
        from app.core.runtime_paths import data_root

        try:
            seed_pilot(Path(pilot_source), data_root())
        except (OSError, ValueError, RuntimeError, TypeError, KeyError, AttributeError):
            pilot_warning = True
    ensure_data_dirs()
    ensure_user_config()

    if sys.platform == 'win32':
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('SmartPost.Desktop')

    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication, QMessageBox
    from app.gui.main_window import MainWindow

    from app.delivery.gateway import cerrar_servicio

    app = QApplication(sys.argv)
    app.aboutToQuit.connect(cerrar_servicio)
    app.setApplicationName("SmartPost")
    app.setOrganizationName("SmartPost")
    icon = resource_path("assets/smartpost.ico")
    if icon.exists():
        app.setWindowIcon(QIcon(str(icon)))
    app.setStyle("Fusion")
    window = MainWindow()
    window.show()
    if pilot_warning:
        QMessageBox.warning(window, "Configuración del piloto",
                            "No pude copiar todos los datos de SmartPost. Cerrá tu versión anterior y volvé a abrir el piloto.")
    result = app.exec()
    if window.restart_target:
        try:
            launch_version(window.restart_target)
        except OSError:
            QMessageBox.warning(None, 'SmartPost', 'No pude reiniciar. Abrí SmartPost desde tu acceso directo.')
    return result


if __name__ == "__main__":
    raise SystemExit(main())
