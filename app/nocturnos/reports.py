"""Excel y foto del cierre nocturno. No necesita Microsoft Office."""
import re
from collections import Counter
from datetime import datetime
from io import BytesIO
from urllib.parse import parse_qs, urlsplit

from openpyxl import load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from PIL import Image, ImageDraw, ImageFont

from app.core.config import resolve_path
from app.core.dates import business_now
from app.core.models import RunContext
from app.core.runtime_paths import resource_path, user_path
from app.core.state import StateDB
from app.core.utils import normalize_text
from app.delivery.baileys_engine import WhatsAppError
from app.delivery.documents import enviar_documento
from app.delivery.gateway import operacion
from app.nocturnos.export21 import dashboard, export_report
from app.nocturnos.service import ALL, NightError, web_exports
from app.nocturnos.zones import capture_zones

SERVICES = {"flex":"FLEX", "ecommerce":"Same Day", "ecommerce2448":"24-48", ALL:"Todos"}
SKY = "FF00B0F0"


def display(cell):
    value = cell.value
    if value is None:
        return ""
    if isinstance(value, (float, int)):
        if "%" in cell.number_format:
            return f"{value:.2%}"
        if isinstance(value, float):
            return f"{value:.2f}"
    return str(value).strip()


def style_grid(sheet, total=False):
    side = Side(style="thin", color="FF232832")
    border = Border(left=side, right=side, top=side, bottom=side)
    widths = [0] * sheet.max_column
    for row in sheet.iter_rows():
        emphasis = row[0].row == 1 or (total and row[0].row == sheet.max_row)
        height = 1
        for cell in row:
            if emphasis:
                cell.fill = PatternFill("solid", fgColor=SKY)
            blue = cell.fill.patternType and cell.fill.fgColor.value == "FF0070C0"
            cell.font = Font(name="Calibri", size=11, bold=emphasis or bool(blue),
                             color="FFFFFFFF" if blue else "FF111827")
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cell.border = border
            text = display(cell)
            col = cell.column - 1
            widths[col] = max(widths[col], min(65, len(text)*1.35 + 5))
            height = max(height, 1 + len(text)//45, len(text.splitlines()))
        sheet.row_dimensions[row[0].row].height = (27 if emphasis else 21)*height
    for col, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(col)].width = max(11, width)


def font(weight):
    face = ImageFont.truetype(str(resource_path("assets/fonts/InterVariable.ttf")), 22)
    face.set_variation_by_axes([16, weight])
    return face


def wrap(face, text, limit):
    lines = []
    for paragraph in text.splitlines() or [""]:
        line = ""
        for word in paragraph.split():
            if line and face.getlength(line+" "+word) > limit:
                lines.append(line)
                line = ""
            line = f"{line} {word}".strip()
        lines.append(line)
    return lines


def render_png(path):
    sheet = load_workbook(path, data_only=True).active
    regular, bold = font(475), font(700)
    widths = [68] * sheet.max_column
    rows = []
    for cells in sheet.iter_rows():
        row = []
        for cell in cells:
            face = bold if cell.font.bold else regular
            lines = wrap(face, display(cell), 200 if cell.row == 1 else 370)
            idx = cell.column - 1
            widths[idx] = max(widths[idx], int(max(map(face.getlength, lines))) + 26)
            fill = cell.fill.fgColor
            bg = "#FFFFFF"
            if cell.fill.patternType == "solid":
                bg = "#" + fill.rgb[-6:] if fill.type == "rgb" else "#A6A6A6"
            row.append((lines, face, bg))
        rows.append((max(len(item[0]) for item in row)*29 + 14, row))
    width, height = sum(widths), sum(h for h,_ in rows)
    if width * height > 64_000_000:
        raise NightError("La tabla es demasiado grande para una foto. Acotá el rango de fechas.")
    image = Image.new("RGB", (width+2, height+2), "white")
    draw = ImageDraw.Draw(image)
    y = 0
    for h, row in rows:
        x = 0
        for w, (lines, face, bg) in zip(widths, row):
            draw.rectangle((x,y,x+w+1,y+h+1), fill=bg, outline="#232832", width=2)
            color = "white" if bg == "#0070C0" else "#111827"
            for j, line in enumerate(lines):
                draw.text((x+w/2, y+h/2 + (j-(len(lines)-1)/2)*29), line,
                          font=face, fill=color, anchor="mm")
            x += w
        y += h
    target = path.with_suffix(".png")
    image.save(target)
    return target


def _verify_clients(book, data, service, filename):
    # En rango personalizado, la fecha y el corte del nombre corresponden al
    # panel inicial. El rango real se comprueba en la consulta y en la pantalla.
    if not filename.casefold().startswith(f"estados_cliente_{service}_"):
        raise NightError(f"El Excel descargado no es de {SERVICES[service]}. No se envió el reporte.")
    if "Estados por Cliente" not in book.sheetnames or book.active.title != "Estados por Cliente":
        raise NightError("El Excel de Clover no contiene la tabla de Estados por Cliente esperada.")
    sheet = book.active

    def count(value):
        if value is None or value == "":
            return 0
        if isinstance(value, bool) or not str(value).strip().isdigit():
            raise ValueError
        return int(value)

    try:
        columns = data["columnas"]
        states = [str(c["estado_id"]) for c in columns]
        headers = [normalize_text(c["estado_nombre"]) for c in columns]
        if not states or not data["filas"] or len(states) != len(set(states)):
            raise ValueError
        if ([normalize_text(c.value) for c in sheet[1][2:]] != ["CLIENTE", *headers, "TOTAL"]
                or normalize_text(sheet.cell(sheet.max_row, 3).value) != "TOTAL"):
            raise ValueError
        expected = Counter()
        totals = [0] * (len(states) + 1)
        for row in data["filas"]:
            counts = [count(row["estados"].get(key)) for key in states] + [count(row["total"])]
            expected[(str(row["cliente_nombre"]).strip(), *counts)] += 1
            totals = [a+b for a,b in zip(totals, counts)]
        actual = Counter(
            (str(name).strip(), *(count(v) for v in values))
            for name, *values in sheet.iter_rows(min_row=2, max_row=sheet.max_row-1, min_col=3, values_only=True)
        )
        final = [count(c.value) for c in sheet[sheet.max_row][3:]]
    except (KeyError, IndexError, AttributeError, ValueError, TypeError) as exc:
        raise NightError("No pude verificar las columnas de Estados por Cliente en Clover. No se envió el reporte.") from exc
    if actual != expected or final != totals:
        raise NightError("Los pedidos por cliente y estado difieren de la consulta de Clover. Volvé a exportar.")
    return sheet


async def download_clients(start, end, service, *, captures=None):
    if end < start:
        raise NightError("Revisá las fechas del reporte.")
    expected = dict(fechaDesde=start.isoformat(), fechaHasta=end.isoformat(), tipo=service,
                    corte="23:59", corteDesde="00:00")
    def matches(response, endpoint):
        parsed = urlsplit(response.url)
        if parsed.netloc != "smartpost.askcloverbi.com" or parsed.path != "/api/nocturno/" + endpoint:
            return False
        params = parse_qs(parsed.query)
        return all(params.get(k)==[v] for k,v in expected.items())

    async with dashboard() as page:
        clients = page.expect_response(lambda r: matches(r, "tabla-cliente-estados"), timeout=60000)
        zones = page.expect_response(lambda r: matches(r, "guias-por-zona"), timeout=60000)
        async with clients as pending, zones as routes:
            await page.get_by_text("Personalizado", exact=True).click()
            await page.get_by_text("Rango", exact=True).click()
            dates = page.locator("input[type=date]")
            # Para un rango futuro se mueve primero el extremo superior.
            if start.isoformat() > await dates.last.input_value():
                await dates.last.fill(end.isoformat())
            await dates.first.fill(start.isoformat())
            await dates.last.fill(end.isoformat())
            await page.get_by_role("button", name=SERVICES[service], exact=True).first.click()
        zone_response = await routes.value
        if not zone_response.ok:
            raise NightError("No pude consultar En Ruta por Zona. No se envió el lote.")
        zone_rows = await zone_response.json()
        if not isinstance(zone_rows, list):
            raise NightError("Clover no devolvió las guías por zona. No se envió el lote.")
        response = await pending.value
        if not response.ok:
            raise NightError("No pude consultar Estados por Cliente en Clover BI.")
        data = await response.json()
        if not data["filas"]:
            raise NightError("No hay pedidos para ese servicio y rango en Clover BI.")
        heading = page.locator("h2").filter(has_text=re.compile(
            r"^Estados por Cliente\s*—\s*" + re.escape(SERVICES[service]) + "$", re.I))
        export = heading.locator("..").get_by_role("button", name=re.compile("Exportar"))
        await export.scroll_into_view_if_needed()
        async with page.expect_download() as waiting:
            await export.click()
        download = await waiting.value
        if (await dates.first.input_value() != expected["fechaDesde"]
                or await dates.last.input_value() != expected["fechaHasta"]):
            raise NightError("Clover cambió el rango de fechas. Volvé a consultar antes de enviar.")
        book = load_workbook(BytesIO((await download.path()).read_bytes()))
        sheet = _verify_clients(book, data, service, download.suggested_filename)
        style_grid(sheet, total=True)
        folder = (web_exports.get() or user_path("output/nocturnos")) / start.isoformat() / business_now().strftime("%H%M%S-%f")
        folder.mkdir(parents=True)
        path = folder / f"Reporte 23 - {SERVICES[service]} - {start} al {end}.xlsx"
        route_columns = [c.column for c in sheet[1] if normalize_text(c.value).startswith("EN RUTA")]
        if route_columns and int(sheet.cell(sheet.max_row, route_columns[0]).value or 0) != len(zone_rows):
            raise NightError("El total en ruta difiere del detalle por zonas. Volvé a exportar.")
        book.save(path)
        photos = await capture_zones(page, SERVICES[service], zone_rows, folder)
        if captures is not None:
            captures.extend(photos)
        return path


def group_name(cfg, hour):
    return str(cfg.get("nocturnos", {}).get(f"grupo_{hour}") or "").strip()


DEFAULT_MESSAGES = {"21": "Efectividad del día {fecha}", "23": "% final", "sameday": "Same Day"}


def caption(cfg, hour, service):
    key = "sameday" if hour == 23 and service == "ecommerce" else str(hour)
    template = cfg.get("nocturnos", {}).get("mensaje_" + key, DEFAULT_MESSAGES[key])
    return template.replace("{fecha}", business_now().strftime("%d/%m"))


async def send_photo(cfg, hour, path, *, service="flex", captures=()):
    group = group_name(cfg, hour)
    files = [path, *captures]
    if not group:
        return f"Se guardaron {len(files)} imágenes. Para enviarlas completá el grupo de las {hour} en Configuración → WhatsApp."
    run = RunContext(path.parent.name, datetime.fromisoformat(path.parent.parent.name), path.parent)
    state = StateDB(resolve_path(cfg, "state_db"))
    # enviar_documento interpreta llaves. El texto del operador es literal.
    text = caption(cfg, hour, service).replace("{", "{{").replace("}", "}}")
    captions = {0: text, 1: "En ruta"}
    done = 0
    skipped = 0
    try:
        async with operacion(cfg, motor="baileys") as wa:
            for index, photo in enumerate(files):
                result = await enviar_documento(wa, photo, f"Reporte {hour}", group, f"nocturnos:{hour}",
                                                True, None, cfg["whatsapp"], state, run, captions.get(index, ""))
                if result["status"] == "already_sent":
                    skipped += 1
                elif result["status"] != "sent":
                    reason = result.get("reason") or "Revisá el grupo antes de repetir."
                    return f"Lote detenido en la foto {index+1} de {len(files)}. {reason}"
                done += 1
    except WhatsAppError as exc:
        return f"Lote detenido después de {done} de {len(files)} fotos. {exc}"
    finally:
        state.close()
    return f"{done-skipped} fotos enviadas a {group}." + (f" Ya enviadas: {skipped}." if skipped else "")


async def produce(cfg, hour, start, end, service, session, *, send=False):
    if send and not group_name(cfg, hour):
        raise NightError(f"Completá el grupo de las {hour} en Configuración → WhatsApp.")
    captures = []
    if hour == 21:
        service = "flex"
        path = await export_report(start, end, service, session)
    elif hour == 23 and service in ("flex", "ecommerce"):
        path = await download_clients(start, end, service, captures=captures)
    else:
        raise NightError("Elegí el reporte de las 21, FLEX o Same Day.")
    photo = render_png(path)
    if not send:
        return photo, f"Excel y {1+len(captures)} imagen(es) guardados sin enviar."
    try:
        status = await send_photo(cfg, hour, photo, service=service, captures=captures)
    except Exception:
        status = "Imágenes guardadas. No pude confirmar el envío. Revisá WhatsApp antes de repetir."
    if hour == 23 and not captures:
        status += " Sin pedidos en ruta."
    return photo, status
