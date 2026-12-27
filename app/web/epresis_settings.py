"""Acceso compartido del único proceso web. Las credenciales nunca se devuelven al navegador."""
import asyncio
import base64
import json
import logging
import os
import threading
import uuid
from tempfile import NamedTemporaryFile
from pathlib import Path

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.core.config import epresis_settings, load_config
from app.core.runtime_paths import data_root
from app.descarga.credentials import ENV_PASSWORD, ENV_USER


def _storage(value=None):
    url = os.getenv("DATABASE_URL", "").strip()
    if url:
        import psycopg
        with psycopg.connect(url, connect_timeout=8) as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS smartpost_web_epresis "
                         "(id INTEGER PRIMARY KEY, token TEXT NOT NULL)")
            if value is None:
                row = conn.execute("SELECT token FROM smartpost_web_epresis WHERE id=1").fetchone()
                return row[0] if row else None
            conn.execute("INSERT INTO smartpost_web_epresis VALUES (1, %s) "
                         "ON CONFLICT (id) DO UPDATE SET token=EXCLUDED.token", (value,))
        return
    path = data_root() / "web-epresis.enc"
    if value is None:
        return path.read_text("ascii") if path.exists() else None
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(value.encode("ascii"))
    Path(tmp.name).replace(path)


class WebCredentials:
    def __init__(self, secret):
        key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
                   info=b"smartpost/epresis/web/v1").derive(secret.encode())
        self._cipher = Fernet(base64.urlsafe_b64encode(key))
        self._lock = threading.Lock()
        self._current = None

    def current(self):
        with self._lock:
            if self._current is None:
                try:
                    saved = _storage()
                    if saved:
                        user, password, profile = json.loads(self._cipher.decrypt(saved.encode("ascii")))
                        self._current = user, password, uuid.UUID(profile).hex
                    else:
                        self._current = os.getenv(ENV_USER, "").strip(), os.getenv(ENV_PASSWORD, ""), ""
                except Exception:
                    raise RuntimeError("No pude leer el acceso a Epresis. Revisá Configuración.") from None
            return self._current

    def save(self, user, password):
        values = user, password, uuid.uuid4().hex
        encrypted = self._cipher.encrypt(json.dumps(values).encode()).decode("ascii")
        with self._lock:
            _storage(encrypted)
            self._current = values


async def check_login(user, password):
    from playwright.async_api import async_playwright
    from app.descarga.auth import perform_login

    settings = epresis_settings(load_config())
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            page = await browser.new_page()
            await asyncio.wait_for(perform_login(page, settings, logging.getLogger("WEB.EPRESIS"),
                                                 credentials=(user, password)), timeout=45)
        finally:
            await browser.close()
