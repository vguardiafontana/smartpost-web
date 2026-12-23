"""Capturas paginadas del bloque En Ruta por Zona de Clover BI."""
from collections import Counter
import re

from app.core.utils import normalize_text, safe_filename
from app.nocturnos.service import NightError


def chunks(count):
    pages = (count + 9) // 10
    return [(i * count // pages, (i + 1) * count // pages) for i in range(pages)]


# Copiar el bloque conserva los estilos de Clover sin alterar la tabla original.
_CAPTURE = """(zone, params) => {
    const {start, end, service, number, pages} = params;
    const copy = zone.cloneNode(true);
    const rows = [...copy.querySelectorAll('tbody tr')];
    rows.forEach((row, i) => { if (i < start || i >= end) row.remove(); });
    const header = copy.querySelector('.zona-header');
    const name = header.firstChild.textContent.trim();
    header.textContent = name + '   ·   ' + service + '   ·   En ruta   ·   ' +
        (start+1) + '–' + end + ' de ' + rows.length + '   ·   ' + number + '/' + pages;
    const root = document.createElement('div');
    root.id = 'smartpost-zone';
    root.className = 'report-section';
    root.style.cssText = 'position:fixed;left:0;top:0;z-index:2147483647;width:1600px;padding:0;margin:0;background:#161b22;';
    root.appendChild(copy);
    document.body.appendChild(root);
    copy.style.cssText = 'margin:0;max-height:none;height:auto;width:100%;overflow:visible;';
    const scroll = copy.querySelector('.table-scroll');
    scroll.style.cssText = 'overflow:visible;max-height:none;height:auto;width:100%';
    const table = copy.querySelector('table');
    table.style.cssText = 'width:100%;table-layout:fixed;min-width:0';
    const widths = [6,9,15,12,10,13,13,9,13];
    for (const cell of table.querySelectorAll('td,th')) {
        cell.style.cssText = 'white-space:normal;overflow-wrap:anywhere;max-width:none;overflow:visible;padding:10px 6px;font-size:15px;line-height:1.3;position:static;';
        cell.style.width = widths[cell.cellIndex] + '%';
    }
    for (const label of copy.querySelectorAll('.sortable-th__label')) {
        label.style.cssText = 'font-size:13px;white-space:normal;overflow:visible';
    }
    header.style.fontSize = '19px';
    return {name, ids:[...copy.querySelectorAll('tbody tr')].map(r=>r.cells[0].innerText.trim()),
        fits:root.getBoundingClientRect().bottom <= innerHeight && root.scrollWidth <= innerWidth &&
             ![...table.querySelectorAll('td,th')].some(c=>c.scrollWidth > c.clientWidth+1)};
}"""


async def capture_zones(page, service, rows, folder):
    expected = Counter((normalize_text(r.get("zona_grupo") or "Sin zona"), str(r["id"])) for r in rows)
    if not expected:
        return []
    if len({guide for _, guide in expected}) != len(rows):
        raise NightError("Clover devolvió guías duplicadas en ruta. No se envió el lote.")
    heading = page.locator("h2").filter(has_text=re.compile(
        r"^En Ruta por Zona\s*—\s*" + re.escape(service) + "$", re.I))
    groups = heading.locator("../..").locator(".zona-group")
    await groups.first.wait_for(timeout=30000)
    await page.set_viewport_size({"width": 1660, "height": 2200})
    await page.evaluate("document.fonts.ready")
    images, seen = [], Counter()
    for index in range(await groups.count()):
        group = groups.nth(index)
        count = await group.locator("tbody tr").count()
        parts = chunks(count)
        for number, (start, end) in enumerate(parts, 1):
            try:
                info = await group.evaluate(_CAPTURE, dict(start=start, end=end, service=service,
                                                           number=number, pages=len(parts)))
                zone = normalize_text(info["name"])
                if not info["fits"] or len(info["ids"]) != end - start:
                    raise NightError("Una fila de Clover no entra completa en la captura. No se envió el lote.")
                seen.update((zone, guide) for guide in info["ids"])
                name = f"Reporte 23 - {service} - {index+1:02} {safe_filename(zone)} - {number:02}.png"
                image = await page.locator("#smartpost-zone").screenshot(animations="disabled")
                images.append((folder / name, image))
            finally:
                await page.evaluate("document.getElementById('smartpost-zone')?.remove()")
    if seen != expected:
        raise NightError("Las guías capturadas no coinciden con Clover. No se envió el lote. Volvé a consultar.")
    for path, image in images:
        path.write_bytes(image)
    return [path for path, _ in images]
