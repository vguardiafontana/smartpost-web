"""Reuse one authenticated Epresis session for an entire report batch."""
from __future__ import annotations

from contextlib import asynccontextmanager

from playwright.async_api import async_playwright

from app.core.config import epresis_settings, resolve_path
from app.core.runtime_paths import chromium_options
from .auth import ensure_authenticated, extract_csrf_token, navigate_to_guide_search
from .epresis_api import EpresisAPI


class ReportSession:
    def __init__(self, cfg: dict, logger, visible: bool = False):
        self.cfg = cfg
        self.settings = None
        self.logger = logger.getChild("EPRESIS")
        self.visible = visible
        self.playwright = self.context = self.page = None
        self._client_api = self._guide_api = None

    async def _start(self):
        if self.context is not None:
            return
        try:
            self.settings = epresis_settings(self.cfg)
            self.playwright = await async_playwright().start()
            profile = resolve_path(self.cfg, "epresis_profile")
            profile.mkdir(parents=True, exist_ok=True)
            self.context = await self.playwright.chromium.launch_persistent_context(
                **chromium_options(),
                user_data_dir=str(profile),
                headless=False if self.visible else bool(self.settings.get("headless", True)),
                accept_downloads=False,
            )
            self.page = self.context.pages[0] if self.context.pages else await self.context.new_page()
            await ensure_authenticated(self.page, self.settings, self.logger)
        except BaseException:
            await self.close()
            raise

    async def clients(self) -> EpresisAPI:
        await self._start()
        if self._client_api is None:
            self._client_api = EpresisAPI(self.context.request, self.settings, "", self.logger,
                                         referer=self.page.url or self.settings["base_url"])
        return self._client_api

    async def guides(self) -> EpresisAPI:
        await self._start()
        if self._guide_api is None:
            guides_url = await navigate_to_guide_search(self.page, self.settings, self.logger)
            csrf = await extract_csrf_token(self.page)
            self._guide_api = EpresisAPI(self.context.request, self.settings, csrf, self.logger, referer=guides_url)
        return self._guide_api

    async def close(self):
        context, playwright = self.context, self.playwright
        self.context = self.playwright = self.page = self._guide_api = self._client_api = None
        if context is not None:
            try:
                await context.close()
            except Exception as exc:
                self.logger.debug("No se pudo cerrar el navegador de reportes: %s", exc)
        if playwright is not None:
            try:
                await playwright.stop()
            except Exception as exc:
                self.logger.debug("No se pudo cerrar Playwright de reportes: %s", exc)


@asynccontextmanager
async def report_session(cfg, logger, visible, session=None):
    owned = session is None
    session = session or ReportSession(cfg, logger, visible)
    try:
        yield session
    finally:
        if owned:
            await session.close()
