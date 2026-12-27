"""Recursos locales, dictado y lectura de imágenes del operador."""
import ctypes
import json
import os
from pathlib import Path
import subprocess
import tempfile

from PIL import Image, ImageFilter, ImageOps
import zxingcpp

HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def run(args, timeout=90):
    result = subprocess.run(args, capture_output=True, timeout=timeout, creationflags=HIDDEN,
                            stdin=subprocess.DEVNULL)
    if result.returncode:
        raise ValueError("Falló el componente local. Revisá los modelos o usá la entrada manual.")
    return result.stdout.decode("utf8", errors="replace").strip()


class Recorder:
    def __init__(self):
        self.temp = None

    def command(self, text):
        result = ctypes.windll.winmm.mciSendStringW(text, None, 0, None)
        if result:
            raise ValueError("No pude grabar. Revisá el micrófono predeterminado y el permiso de Windows.")

    def start(self):
        self.temp = tempfile.TemporaryDirectory()
        try:
            self.command("open new type waveaudio alias smartpostmic")
            self.command("set smartpostmic time format milliseconds")
            self.command("set smartpostmic bitspersample 16 channels 1 samplespersec 16000 bytespersec 32000 alignment 2")
            self.command("record smartpostmic to 60000")
        except Exception:
            self.cancel()
            raise

    def cancel(self):
        if self.temp:
            ctypes.windll.winmm.mciSendStringW("close smartpostmic", None, 0, None)
            self.temp.cleanup()
            self.temp = None

    def stop(self):
        tmp = self.temp
        try:
            self.command("stop smartpostmic")
            self.command(f'save smartpostmic "{tmp.name}\\voz.wav"')
            self.command("close smartpostmic")
            self.temp = None
            return tmp
        except Exception:
            self.cancel()
            raise


def photo_parts(path):
    with Image.open(path) as original:
        img = ImageOps.exif_transpose(original).convert("RGB")
    codes = []
    img.thumbnail((3000,3000))
    gray = ImageOps.autocontrast(img.convert("L"))
    if max(gray.size) < 1800:
        factor = min(3,1800/max(gray.size))
        gray = gray.resize(tuple(round(d*factor) for d in gray.size), Image.Resampling.LANCZOS)
    sharp = gray.filter(ImageFilter.UnsharpMask(radius=2, percent=160, threshold=4))
    for variant in (img, sharp):
        for barcode in zxingcpp.read_barcodes(variant):
            text = barcode.text.strip()
            if text.startswith("{"):
                try:
                    text = str(json.loads(text).get("id") or "")
                except ValueError:
                    continue
            if text and text.isdigit() and text not in codes:
                codes.append(text)
    with tempfile.TemporaryDirectory() as temp:
        for n, variant in enumerate((gray, sharp)):
            variant.save(Path(temp) / f"{n}.png")
        try:
            out = run([Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe",
                       "-NoProfile", "-NonInteractive", "-Command",
                       Path(__file__).with_name("ocr.ps1").read_text(encoding="utf8").replace(
                           "__FOLDER__", temp.replace("'", "''"))], 40)
            results = json.loads(out)
            texts = list(dict.fromkeys(t.strip() for t in results if t.strip()))
            return codes, texts, ""
        except (ValueError, OSError, subprocess.TimeoutExpired):
            return codes, [], "No pude leer el texto. Revisá el reconocimiento de texto en Idiomas de Windows."


def read_photo(path):
    codes, texts, warning = photo_parts(path)
    lines = ["Código leído: " + s for s in codes]
    if not texts:
        lines.append(warning or "No se distinguió texto. Probá con un recorte más nítido.")
    for i, value in enumerate(texts):
        lines.append(("Segunda lectura distinta, verificá los números:" if i else "Texto a revisar:") + "\n" + value)
    return "\n\n".join(lines)
