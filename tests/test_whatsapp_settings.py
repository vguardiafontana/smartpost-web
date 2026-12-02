import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def test_dialog_defaults_to_baileys_and_offers_playwright(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    import app.gui.settings_dialog as settings
    import yaml
    from pathlib import Path

    app = QApplication.instance() or QApplication([])
    cfg = yaml.safe_load(Path("config.default.yaml").read_text(encoding="utf-8"))
    monkeypatch.setattr(settings, "load_config", lambda: cfg)
    monkeypatch.setattr(settings, "get_credentials", lambda: ("prueba", None))
    dialog = settings.SettingsDialog()
    assert dialog.wa_engine.currentData() == "baileys"
    assert dialog.wa_engine.itemData(dialog.wa_engine.findText("Baileys (sin navegador)")) == "baileys"
    assert dialog.wa_engine.itemData(dialog.wa_engine.findText("WhatsApp Web (compatibilidad)")) == "playwright"
    dialog.close()
    app.processEvents()
