# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
import json
from PyInstaller.utils.hooks import collect_data_files, collect_submodules
import playwright

ROOT = Path(SPECPATH).resolve().parent
BROWSERS = ROOT / "build" / "playwright-browsers"
PLAYWRIGHT_PKG = Path(playwright.__file__).resolve().parent
PLAYWRIGHT_DRIVER = PLAYWRIGHT_PKG / "driver"

if not BROWSERS.exists():
    raise SystemExit(
        "Falta build/playwright-browsers. Ejecutá packaging/build_windows.ps1; "
        "ese script descarga Chromium antes de PyInstaller."
    )

# Sólo las revisiones que requiere el Playwright fijado; nunca versiones antiguas
# ni el shell separado. La edición de Windows usa el navegador completo en ambos modos.
manifest = json.loads((PLAYWRIGHT_DRIVER / 'package' / 'browsers.json').read_text(encoding='utf-8'))
components = [f"{item['name']}-{item['revision']}" for item in manifest['browsers']
              if item['name'] in {'chromium', 'ffmpeg', 'winldd'}]
for component in components:
    if not (BROWSERS / component).is_dir():
        raise SystemExit(f'Falta el componente de navegador {component}')
browser_manifest = ROOT / 'build' / 'browser-components.json'
browser_manifest.write_text(json.dumps(components), encoding='utf-8')

datas = [
    (str(ROOT / "app" / "ia" / "ocr.ps1"), "app/ia"),
    (str(ROOT / "build" / "desktop-version.txt"), "."),
    (str(ROOT / "assets" / "TEMPLATE_REPORTE.xlsx"), "assets"),
    (str(ROOT / "assets" / "REGLAS_REPORTES.md"), "assets"),
    (str(ROOT / "assets" / "smartpost.ico"), "assets"),
    (str(ROOT / "assets" / "fonts"), "assets/fonts"),
    (str(ROOT / "assets" / "icons"), "assets/icons"),
    (str(ROOT / "extension-denuncias"), "extension-denuncias"),
    (str(ROOT / "config.default.yaml"), "."),
    (str(browser_manifest), "playwright-browsers"),
]
datas += [(str(BROWSERS / name), f'playwright-browsers/{name}') for name in components]
bridge = ROOT / 'build' / 'whatsapp_bridge'
for path in bridge.rglob('*'):
    if (path.is_file() and path.name.lower() != 'node.exe'
            and not path.name.endswith(('.map', '.d.ts', '.d.mts', '.d.cts'))):
        datas.append((str(path), str(Path('whatsapp_bridge') / path.relative_to(bridge).parent)))
# Playwright needs its Node driver at runtime. collect_data_files() does not reliably
# preserve node.exe in a frozen Windows app, so bundle it explicitly.
datas += collect_data_files("playwright", excludes=["driver/**"])
if (PLAYWRIGHT_DRIVER / "package").exists():
    datas.append((str(PLAYWRIGHT_DRIVER / "package"), "playwright/driver/package"))
datas.append((str(PLAYWRIGHT_DRIVER / "LICENSE"), "playwright/driver"))

binaries = []
node_name = "node.exe" if __import__("sys").platform == "win32" else "node"
node_path = PLAYWRIGHT_DRIVER / node_name
if node_path.exists():
    binaries.append((str(node_path), "playwright/driver"))
else:
    raise SystemExit(f"Falta el driver Node de Playwright: {node_path}")

hiddenimports = []
hiddenimports += collect_submodules("keyring.backends")

a = Analysis(
    [str(ROOT / "desktop.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "numpy", "pandas", "polars"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="SmartPost",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ROOT / "assets" / "smartpost.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="SmartPost",
)
