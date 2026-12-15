"""Acceso coordinado al perfil de WhatsApp usado por SmartPost."""
from __future__ import annotations

import os
import threading
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path

from app.core.config import resolve_path
from app.core.runtime_paths import chromium_options

_profile_guard = threading.Lock()


@asynccontextmanager
async def profile_session(cfg: dict, *, visible: bool = True):
    """Una sesión por perfil, también frente a otra instancia de SmartPost."""
    if not _profile_guard.acquire(blocking=False):
        raise RuntimeError("WhatsApp está ocupado en otra operación. Esperá a que termine y reintentá.")
    lock_file = None
    acquired = False
    try:
        if os.environ.get("SMARTPOST_WA_TEST_ONLY") == "1":
            raise RuntimeError("Usá una sesión simulada para probar WhatsApp Web.")
        profile = resolve_path(cfg, "whatsapp_profile")
        profile.mkdir(parents=True, exist_ok=True)
        lock_file = (profile.parent / (profile.name + ".smartpost.lock")).open("a+b")
        lock_file.seek(0)
        if os.name == "nt":
            import msvcrt
            try:
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise RuntimeError("WhatsApp está ocupado en otra instancia de SmartPost. Cerrala y reintentá.") from exc
        else:
            import fcntl
            try:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise RuntimeError("WhatsApp está ocupado en otra instancia de SmartPost. Cerrala y reintentá.") from exc
        acquired = True
        from playwright.async_api import async_playwright
        async with async_playwright() as playwright:
            browser_name = str((cfg.get("whatsapp") or {}).get("browser") or "chromium")
            browser = getattr(playwright, browser_name)
            context = await browser.launch_persistent_context(
                user_data_dir=str(profile), headless=not visible,
                viewport={"width": 1365, "height": 900},
                **(chromium_options() if browser_name == 'chromium' else {}),
            )
            try:
                yield context
            finally:
                await context.close()
    finally:
        if lock_file is not None:
            if acquired:
                if os.name == "nt":
                    import msvcrt
                    lock_file.seek(0)
                    msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
            lock_file.close()
        _profile_guard.release()


async def enviar_archivo(page, path: Path, seller, group, auto_send, screenshots, settings, state, run, message_template=None):
    # Preserve the existing transport and retry ledger during the migration.
    from app.delivery.whatsapp import send_one
    return await send_one(page, path, seller, group, auto_send, screenshots,
                          settings, state, run, message_template=message_template)

async def enviar_texto(page, phone: str, message: str, on_sending):
    """Envía solo cuando el encabezado permite comprobar el número de destino."""
    import asyncio
    import re
    import time
    from app.delivery.whatsapp import _first_visible

    from urllib.parse import urlencode
    digits = re.sub(r'\D', '', phone)
    # WhatsApp Web's direct-chat URL is equivalent to wa.me, while remaining
    # inside the controlled browser so Playwright can complete the send.
    link = 'https://web.whatsapp.com/send?' + urlencode({'phone': digits, 'text': message})
    await page.goto(link, wait_until='domcontentloaded')
    from urllib.parse import urlparse, parse_qs
    address = urlparse(page.url)
    if address.hostname != 'web.whatsapp.com' or parse_qs(address.query).get('phone') != [digits]:
        return {'status': 'not_sent', 'reason': 'WhatsApp no abrió el chat del número solicitado.'}
    chat = page.locator('#main')
    await chat.locator('header').first.wait_for(state='visible', timeout=30000)
    textbox_locator = chat.locator('footer [contenteditable="true"][role="textbox"]')
    await textbox_locator.first.wait_for(state='visible', timeout=30000)
    textbox = await _first_visible(textbox_locator)
    if textbox is None:
        return {'status': 'not_sent', 'reason': 'No se pudo abrir un chat válido para este número.'}
    await textbox.fill(message)
    outgoing = page.locator('.message-out')
    count = await outgoing.count()
    expected = ' '.join(message.split())
    on_sending()
    try:
        await textbox.press('Enter')
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if await outgoing.count() > count and await outgoing.last.is_visible():
                actual = ' '.join((await outgoing.last.inner_text()).split())
                if expected in actual:
                    return {'status': 'sent', 'reason': ''}
            await asyncio.sleep(0.2)
    except Exception:
        pass
    return {'status': 'unconfirmed', 'reason': 'Revisá el chat antes de volver a enviar.'}



@contextmanager
def file_lock(path):
    """Exclusión entre instancias de SmartPost, independiente del motor."""
    from app.delivery.baileys_engine import WhatsAppError

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            lock = lambda: msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            unlock = lambda: msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            lock = lambda: fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            unlock = lambda: fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        try:
            lock()
        except OSError:
            raise WhatsAppError("BUSY") from None
        try:
            yield
        finally:
            handle.seek(0)
            unlock()


_operation_guard = threading.Lock()


def hay_operacion_activa():
    return _operation_guard.locked()


def cerrar_servicio():
    from app.delivery.baileys_engine import cerrar_puente

    cerrar_puente()


def motor_elegido(cfg):
    return cfg.get("whatsapp", {}).get("engine", "baileys")


@asynccontextmanager
async def operacion(cfg, *, dry_run=False, motor=None, engine=None, prueba=False):
    from app.core.runtime_paths import data_root
    from app.delivery.baileys_engine import BaileysEngine, WhatsAppError
    from app.delivery.playwright_engine import PlaywrightEngine

    if not _operation_guard.acquire(blocking=False):
        raise WhatsAppError("BUSY")
    try:
        with file_lock(data_root() / "runtime" / "whatsapp-operation.lock"):
            selected = motor or motor_elegido(cfg)
            if selected == "playwright":
                cerrar_servicio()
            adapter = engine or (BaileysEngine(cfg) if selected == "baileys" else PlaywrightEngine(cfg))
            yield WhatsAppOperation(adapter, cfg, dry_run=dry_run, prueba=prueba)
    finally:
        _operation_guard.release()


class WhatsAppOperation:
    def __init__(self, engine, cfg, *, dry_run, prueba):
        self.engine = engine
        self.motor = engine.name
        self.cfg = cfg
        self.dry_run = dry_run
        self.prueba = prueba

    def _validate_send(self):
        from app.delivery.baileys_engine import WhatsAppError

        pilot = os.environ.get("SMARTPOST_WA_PILOT") == "1"
        if pilot and not self.prueba:
            raise WhatsAppError("PILOT_ONLY")

    async def estado(self):
        return await self.engine.estado()

    async def vincular(self, **kwargs):
        return await self.engine.vincular(**kwargs)

    async def listar_grupos(self):
        return await self.engine.listar_grupos()

    async def resolver_destino(self, destino):
        return await self.engine.resolver_destino(destino)

    async def enviar_texto(self, destino, texto, *, id_envio, antes_de_enviar):
        from app.delivery.types import Resultado

        if self.dry_run:
            return Resultado("preview_only", id_envio)
        self._validate_send()
        return await self.engine.enviar_texto(
            destino, texto, id_envio=id_envio, antes_de_enviar=antes_de_enviar
        )

    async def enviar_archivo(self, destino, ruta, *, nombre, mime, texto, id_envio, antes_de_enviar):
        from app.delivery.types import Resultado

        if self.dry_run:
            return Resultado("preview_only", id_envio)
        self._validate_send()
        return await self.engine.enviar_archivo(
            destino, ruta, nombre=nombre, mime=mime, texto=texto,
            id_envio=id_envio, antes_de_enviar=antes_de_enviar,
        )

    async def archivar_desarchivar(self, *, modo, logger, permitir_playwright=False):
        from app.delivery.baileys_engine import WhatsAppError
        from app.delivery.playwright_engine import PlaywrightEngine

        if self.motor != "playwright" and not permitir_playwright:
            raise WhatsAppError("ARCHIVE_WEB_REQUIRED")
        if os.environ.get("SMARTPOST_WA_TEST_ONLY") == "1":
            raise WhatsAppError("PILOT_ONLY")
        if self.motor != "playwright":
            cerrar_servicio()
        return await PlaywrightEngine(self.cfg).archivar_desarchivar(modo=modo, logger=logger)

    @asynccontextmanager
    async def lote(self):
        if hasattr(self.engine, "lote"):
            async with self.engine.lote() as engine:
                yield WhatsAppOperation(engine, self.cfg, dry_run=self.dry_run, prueba=self.prueba)
        else:
            yield self

    async def limpiar_busqueda(self):
        if hasattr(self.engine, "limpiar_busqueda"):
            await self.engine.limpiar_busqueda()

    async def documento_legacy(self, path, seller, group, auto_send, screenshots, settings, state, run, template):
        if auto_send:
            self._validate_send()
        return await self.engine.documento_legacy(
            path, seller, group, auto_send, screenshots, settings, state, run, template
        )

    async def captura_error(self, path):
        if hasattr(self.engine, "captura_error"):
            await self.engine.captura_error(path)
            return True
        return False


def abrir_chat_manual(cfg, telefono):
    from urllib.parse import quote

    if motor_elegido(cfg) == "playwright":
        return None
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices

    digits = "".join(ch for ch in telefono if ch.isascii() and ch.isdigit())
    return QDesktopServices.openUrl(QUrl("https://wa.me/" + quote(digits)))


async def abrir_sesion_chat_legacy(cfg, pending):
    from app.delivery.playwright_engine import abrir_chat_legacy

    await abrir_chat_legacy(cfg, pending)


_dispatch_local = {}
_rollback_until = {}


def recordar_despacho(state):
    import time
    from collections import deque

    points = _dispatch_local.setdefault(str(state.path), deque(maxlen=15))
    points.append(time.monotonic())


async def esperar_turno(cfg, state, on_wait=None):
    """Se llama con el bloqueo de la operación tomado."""
    import asyncio
    import time

    now = time.time()
    times = state.dispatch_times(now - 60)
    minimum = max(3000, int(cfg.get("whatsapp", {}).get("performance", {}).get("between_sends_ms", 150))) / 1000
    key = str(getattr(state, "path", ""))
    tick = time.monotonic()
    local = _dispatch_local.get(key, ())
    delay = max(0, minimum - (tick - local[-1])) if local else 0
    if len(local) >= 15:
        delay = max(delay, 60 - (tick - local[-15]))
    if times and times[-1] > now:
        # Tras un retroceso del reloj, dar margen a todos los intentos persistidos.
        until = _rollback_until.setdefault(key, tick + 60)
        delay = max(delay, until - tick)
        times = [stamp for stamp in times if stamp <= now]
    elif key in _rollback_until:
        del _rollback_until[key]
    if times:
        delay = max(delay, minimum - (now - times[-1]))
        if len(times) >= 15:
            delay = max(delay, 60 - (now - times[-15]))
    if delay > 0:
        if on_wait:
            on_wait()
        await asyncio.sleep(delay)
