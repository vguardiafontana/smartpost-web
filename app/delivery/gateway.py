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
