"""Exportación diurna de Clover BI para el cierre de las 21."""
from contextlib import asynccontextmanager
from io import BytesIO
import re
from urllib.parse import urlsplit

import keyring
from openpyxl import load_workbook
from openpyxl.styles import Color, PatternFill
from playwright.async_api import async_playwright

from app.core.dates import business_now
from app.core.runtime_paths import chromium_options, user_path
from app.core.utils import normalize_text
from app.nocturnos.service import VAULT, NightError, clover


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


async def download_report():
    async with dashboard() as page:
        link = page.get_by_text("Reporte Diurno", exact=True).first
        await link.wait_for()
        async with page.expect_response(lambda r: urlsplit(r.url).path == "/api/diurno/efectividad-por-zona") as pending:
            await link.click()
        response = await pending.value
        if not response.ok:
            raise NightError("Clover no pudo cargar la efectividad por zona.")
        await response.finished()
        date_field = page.locator("input[type=date]")
        report_date = await date_field.input_value()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", report_date):
            raise NightError("Revisá la fecha de Reporte Diurno en Clover BI.")
        heading = page.locator("h2").filter(has_text=re.compile(r"^Efectividad por Zona\b", re.I))
        export = heading.locator("..").get_by_role("button", name=re.compile("Exportar"))
        await export.scroll_into_view_if_needed()
        async with page.expect_download() as waiting:
            await export.click()
        download = await waiting.value
        if not download.suggested_filename.startswith("diurno_zonas_") or report_date not in download.suggested_filename:
            raise NightError("No pude verificar la fecha del Excel de Clover. Volvé a intentar.")
        return report_date, (await download.path()).read_bytes()


async def export_report(start, end, service, session):
    async def verify():
        door, _ = await clover(start, end, service, session=session)
        if door != 0:
            raise NightError(f"Clover indica {door} pedidos en la puerta. No se exportó el reporte.")
    await verify()
    day, raw = await download_report()
    formatted = format_report(raw)
    await verify()
    folder = user_path("output/nocturnos") / day / business_now().strftime("%H%M%S-%f")
    folder.mkdir(parents=True)
    path = folder / f"Reporte 21 - Efectividad por zona - {day}.xlsx"
    path.write_bytes(formatted)
    return path
