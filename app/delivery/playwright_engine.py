"""Adaptador para el motor de compatibilidad de SmartPost."""
import asyncio
import queue
from contextlib import asynccontextmanager

from app.delivery.types import DestinoResuelto, EstadoSesion, Resultado


class PlaywrightEngine:
    name = "playwright"

    def __init__(self, cfg):
        self.cfg = cfg

    async def estado(self):
        return EstadoSesion(self.name, "vinculado")

    async def resolver_destino(self, destino):
        return DestinoResuelto(destino.tipo, destino.valor, destino.valor, "", self.name)

    async def enviar_texto(self, destino, texto, *, id_envio, antes_de_enviar):
        from app.delivery import gateway

        async with self.page_session() as page:
            result = await gateway.enviar_texto(page, destino.id_opaco, texto, antes_de_enviar)
        return Resultado(result["status"], id_envio, detalle=result["reason"])

    @asynccontextmanager
    async def page_session(self):
        from app.delivery.gateway import profile_session
        from app.delivery.whatsapp import wait_until_logged_in

        async with profile_session(self.cfg, visible=not bool(self.cfg.get("whatsapp", {}).get("headless"))) as context:
            page = context.pages[0] if context.pages else await context.new_page()
            await wait_until_logged_in(page)
            yield page

    @asynccontextmanager
    async def lote(self):
        async with self.page_session() as page:
            yield PlaywrightBatch(self.cfg, page)

    async def vincular(self, *, on_qr=None, on_estado=None, cancel=None, timeout_s=300):
        from app.delivery.whatsapp import login_only_gui

        await login_only_gui(self.cfg, timeout_ms=int(timeout_s * 1000))
        return await self.estado()

    async def archivar_desarchivar(self, *, modo, logger):
        from app.delivery.chat_archive import toggle_company_chats

        return await toggle_company_chats(self.cfg, logger, mode=modo)


class PlaywrightBatch(PlaywrightEngine):
    def __init__(self, cfg, page):
        super().__init__(cfg)
        self.page = page

    @asynccontextmanager
    async def page_session(self):
        yield self.page

    async def documento_legacy(self, path, seller, group, auto_send, screenshots, settings, state, run, message_template):
        from app.delivery.gateway import enviar_archivo

        return await enviar_archivo(
            self.page, path, seller, group, auto_send, screenshots, settings, state, run, message_template
        )

    async def limpiar_busqueda(self):
        from app.delivery.whatsapp import _clear_chat_search

        await _clear_chat_search(self.page)

    async def captura_error(self, path):
        await self.page.screenshot(path=str(path), full_page=False)


async def abrir_chat_legacy(cfg, pending):
    from app.delivery.gateway import profile_session
    from app.delivery.whatsapp import wait_until_logged_in

    async with profile_session(cfg, visible=True) as context:
        page = context.pages[0] if context.pages else await context.new_page()
        await wait_until_logged_in(page)
        while not page.is_closed():
            try:
                phone = pending.get_nowait()
            except queue.Empty:
                await asyncio.sleep(0.2)
                continue
            digits = ''.join(ch for ch in phone if ch.isdigit())
            await page.goto(f'https://web.whatsapp.com/send?phone={digits}', wait_until='domcontentloaded')
