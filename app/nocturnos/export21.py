"""Exportación diurna de Clover BI para el cierre de las 21."""
from contextlib import asynccontextmanager
from io import BytesIO
import re
from urllib.parse import parse_qs, urlsplit
from collections import Counter

import keyring
from openpyxl import load_workbook
from openpyxl.styles import Color, PatternFill
from playwright.async_api import async_playwright

from app.core.dates import business_now
from app.core.runtime_paths import chromium_options, user_path
from app.core.utils import normalize_text
from app.nocturnos.service import VAULT, NightError, clover, web_clover, web_exports


def format_report(raw):
    book = load_workbook(BytesIO(raw))
    if "Efectividad por Zona" not in book.sheetnames:
        raise NightError("El archivo de Clover no contiene Efectividad por Zona.")
    sheet = book["Efectividad por Zona"]
    if normalize_text(sheet["A1"].value) != "ZONA" or sheet.max_row < 2:
        raise NightError("El Excel no tiene filas de zonas para exportar.")
    header = PatternFill("solid", fgColor="FF00B0F0")
    colors = {
        "CABA": PatternFill("solid", fgColor="FF0070C0"),
        "NORTE": PatternFill("solid", fgColor="FFFFFF00"),
        "OESTE": PatternFill("solid", fgColor="FF00B050"),
        "SUR": PatternFill("solid", fgColor=Color(theme=0, tint=-0.3499862666707358)),
    }
    for cell in sheet[1]:
        cell.fill = header
    for cell in sheet["A"][1:]:
        zone = normalize_text(cell.value or "").removeprefix("ZONA ")
        if zone in colors:
            cell.fill = colors[zone]
        elif not zone or zone.startswith("SIN ZONA"):
            cell.fill = PatternFill()
    from app.nocturnos.reports import style_grid
    style_grid(sheet)
    output = BytesIO()
    book.save(output)
    return output.getvalue()


@asynccontextmanager
async def dashboard():
    if web_clover.get() is not None:
        email, password = web_clover.get()
    else:
        email = keyring.get_password(VAULT, "cuenta")
        password = email and keyring.get_password(VAULT, email)
    if not password:
        raise NightError("Vinculá Clover BI para exportar el reporte.")
    async with async_playwright() as p:
        browser = await p.chromium.launch(**chromium_options(), headless=True)
        try:
            page = await browser.new_page(accept_downloads=True)
            page.set_default_timeout(45000)
            await page.goto("https://smartpost.askcloverbi.com/", wait_until="domcontentloaded")
            field = page.locator("input[type=password]")
            await field.wait_for()
            if urlsplit(page.url).netloc != "smartpost.askcloverbi.com":
                raise NightError("No pude verificar la página de Clover BI.")
            await page.locator("input").first.fill(email)
            await field.fill(password)
            await field.press("Enter")
            await page.get_by_text("Reporte Diurno", exact=True).first.wait_for()
            yield page
        finally:
            await browser.close()


def _is_flex_response(response, day):
    url = urlsplit(response.url)
    query = parse_qs(url.query)
    return (url.netloc == "smartpost.askcloverbi.com"
            and url.path == "/api/diurno/efectividad-por-zona"
            and query.get("tipo") == ["flex"]
            and query.get("fechaDesde") == query.get("fechaHasta") == [day])


def _verify_flex_sheet(raw, rows):
    fields = ("zona_grupo", "subzona", "en_ruta", "primera_visita", "segunda_visita",
              "tercera_visita", "en_la_puerta", "entregada", "reprogramacion",
              "rechazado", "zona_peligrosa", "otro_estado", "total")
    def signature(values):
        zone, subzone, *counts = values
        return (normalize_text(zone), normalize_text(subzone), *(int(n or 0) for n in counts))
    try:
        book = load_workbook(BytesIO(raw), data_only=True)
        sheet = book["Efectividad por Zona"]
        expected = Counter(signature([r[k] for k in fields]) for r in rows)
        actual = Counter(signature(row) for row in sheet.iter_rows(
            min_row=2, max_col=len(fields), values_only=True))
    except (KeyError, TypeError, ValueError) as exc:
        raise NightError("No pude verificar el formato del reporte FLEX de Clover BI.") from exc
    if not expected or expected != actual or book.active.title != sheet.title:
        raise NightError("El Excel no coincide con las zonas y estados de FLEX. No se envió el reporte.")


async def download_report(start):
    day = start.isoformat()
    async with dashboard() as page:
        link = page.get_by_text("Reporte Diurno", exact=True).first
        async with page.expect_response(lambda r: urlsplit(r.url).path == "/api/diurno/efectividad-por-zona") as pending:
            await link.click()
        initial = await pending.value
        await initial.finished()
        date_field = page.locator("input[type=date]")
        flex = page.get_by_role("button", name="FLEX", exact=True)
        if _is_flex_response(initial, day):
            response = initial
        else:
            async with page.expect_response(lambda r: _is_flex_response(r, day)) as pending:
                if await date_field.input_value() != day:
                    await date_field.fill(day)
                if "tipo-tab-btn--active" not in (await flex.get_attribute("class") or "").split():
                    await flex.click()
            response = await pending.value
        if not response.ok or await date_field.input_value() != day:
            raise NightError("Clover no pudo cargar FLEX para la fecha elegida.")
        rows = await response.json()
        if not isinstance(rows, list) or not rows:
            raise NightError("Clover no devolvió zonas FLEX para la fecha elegida.")
        heading = page.locator("h2").filter(has_text=re.compile(r"^Efectividad por Zona\s*—\s*FLEX$",re.I))
        export = heading.locator("..").get_by_role("button", name=re.compile("Exportar"))
        await export.scroll_into_view_if_needed()
        async with page.expect_download() as waiting:
            await export.click()
        download = await waiting.value
        if not download.suggested_filename.startswith(f"diurno_zonas_flex_{day}_"):
            raise NightError("No pude confirmar que el Excel sea FLEX de la fecha elegida.")
        raw = (await download.path()).read_bytes()
        _verify_flex_sheet(raw, rows)
        return day, raw


async def export_report(start, end, service, session):
    async def verify():
        door, _ = await clover(start, end, "flex", session=session)
        if door != 0:
            raise NightError(f"Clover indica {door} pedidos FLEX en la puerta. No se exportó el reporte.")
    await verify()
    day, raw = await download_report(start)
    formatted = format_report(raw)
    await verify()
    folder = (web_exports.get() or user_path("output/nocturnos")) / day / business_now().strftime("%H%M%S-%f")
    folder.mkdir(parents=True)
    path = folder / f"Reporte 21 FLEX - Efectividad por zona - {day}.xlsx"
    path.write_bytes(formatted)
    return path
