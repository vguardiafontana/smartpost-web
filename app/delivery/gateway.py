"""Acceso coordinado al perfil de WhatsApp usado por SmartPost."""
from __future__ import annotations

import os
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from app.core.config import resolve_path

_profile_guard = threading.Lock()


@asynccontextmanager
async def profile_session(cfg: dict, *, visible: bool = True):
    """Una sesión por perfil, también frente a otra instancia de SmartPost."""
    if not _profile_guard.acquire(blocking=False):
        raise RuntimeError("WhatsApp está ocupado en otra operación. Esperá a que termine y reintentá.")
    lock_file = None
    acquired = False
    try:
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
            browser = getattr(playwright, str((cfg.get("whatsapp") or {}).get("browser") or "chromium"))
            context = await browser.launch_persistent_context(
                user_data_dir=str(profile), headless=not visible,
                viewport={"width": 1365, "height": 900},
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

    digits = re.sub(r'\D', '', phone)
    await page.goto('https://web.whatsapp.com/send?phone=' + digits, wait_until='domcontentloaded')
    header = page.locator('header').first
    await header.wait_for(state='visible', timeout=30000)
    header_text = await header.inner_text()
    header_digits = re.sub(r'\D', '', header_text)
    if digits not in header_digits:
        return {'status': 'not_sent', 'reason': 'No se pudo confirmar el número en el encabezado del chat.'}
    textbox = await _first_visible(page.locator('footer [contenteditable="true"][role="textbox"]'))
    if textbox is None:
        return {'status': 'not_sent', 'reason': 'No se pudo abrir un chat válido para este número.'}
    await textbox.fill(message)
    outgoing = page.locator('.message-out').filter(has_text=message)
    count = await outgoing.count()
    on_sending()
    try:
        await textbox.press('Enter')
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if await outgoing.count() > count and await outgoing.last.is_visible():
                return {'status': 'sent', 'reason': ''}
            await asyncio.sleep(0.2)
    except Exception:
        pass
    return {'status': 'unconfirmed', 'reason': 'Revisá el chat antes de volver a enviar.'}
