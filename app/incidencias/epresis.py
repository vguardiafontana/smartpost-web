"""Consultas de sólo lectura de Control de Rutas IA, guías y distribuidores."""
from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
import logging
import re

from app.busqueda_guias.distributor_profiles import _tokens, related_phones
from app.busqueda_guias.service import (_parse_distributor_text, _related_distributor_rows,
                                        _label_buyer_form, _details_from_row)
from app.cambio_estado.service import _filter_guide
from app.core.async_utils import ordered_map
from app.core.dates import operation_date
from app.core.utils import normalize_text
from app.mensajes_choferes.service import normalize_phone
from app.nocturnos import service as night
from .model import ADDRESS, RETURNS, ISSUES, RETURNED, Incident, IncidentError, state_id

LOG = logging.getLogger("SmartPost.Incidencias")
PANEL = "/admin/ops-ia/control-rutas"
FEED = "/admin/ops-ia/incidencias-consolidadas"


def text(value):
    return str(value or "").strip()


def parse_incidents(data, day, module):
    if not isinstance(data, dict) or data.get("ok") is not True or not isinstance(data.get("guias"), list):
        raise IncidentError("Epresis no devolvió el panel de incidencias. Volvé a consultar.")
    seen = {}
    for item in data["guias"]:
        if not isinstance(item, dict) or not item.get("estado_nombre"):
            raise IncidentError("Epresis no informó el estado de una incidencia.")
        issue = state_id(item["estado_nombre"])
        if issue not in ISSUES or (issue == 48) != (module == ADDRESS):
            continue
        guide = text(item.get("retiro_id"))
        if not guide.isdecimal():
            raise IncidentError("Hay una incidencia sin número de guía. Revisá Control de Rutas IA.")
        row = Incident(day.isoformat(), guide, issue, receipt=text(item.get("remito")),
                       customer=text(item.get("destinatario")), address=text(item.get("domicilio")),
                       driver=text(item.get("distribuidor")), seller=night.seller_name(item))
        if guide in seen:
            old = seen[guide]
            if old.issue != row.issue or old.driver != row.driver or old.receipt != row.receipt:
                old.note = "Incidencias contradictorias"
            continue
        seen[guide] = row
    return list(seen.values())


async def incidents(browser, module, start, end, progress):
    await browser.clients()
    base = browser.settings["base_url"].rstrip("/")
    page = browser.page
    await page.goto(base + PANEL, wait_until="domcontentloaded")
    branch = page.locator("#dashSucursal option").filter(has_text=re.compile(r"\bSMARTPOST\s*$", re.I))
    if await branch.count() != 1:
        raise IncidentError("No pude identificar la sucursal SMARTPOST en Control de Rutas IA.")
    branch_id = await branch.get_attribute("value")
    if not branch_id or not branch_id.isdigit():
        raise IncidentError("No pude confirmar la sucursal de Epresis.")
    rows = []
    day = start
    while day <= end:
        progress(f"Consultando incidencias del {day:%d/%m/%Y}…")
        response = await browser.context.request.get(
            base + FEED, params={"fecha": day.strftime("%d/%m/%Y"), "sucursal_id": branch_id,
                                 "tipo_recorrido_id": "todas"},
            headers={"Referer": base + PANEL, "Accept": "application/json"}, timeout=30000)
        try:
            if not response.ok:
                raise IncidentError(f"Epresis no respondió para el {day:%d/%m} (HTTP {response.status}).")
            rows.extend(parse_incidents(await response.json(), day, module))
        finally:
            await response.dispose()
        day += timedelta(days=1)
    return rows


def customer_phone(raw):
    buyer = raw.get("comprador") or {}
    buyer = buyer if isinstance(buyer, dict) else {}
    flex = raw.get("dato_flex")
    flex = flex if isinstance(flex, dict) else {}
    for value in (raw.get("comprador_celular"), buyer.get("celular"), raw.get("comprador_telefono"),
                  buyer.get("telefono"), raw.get("telefono_comprador"), raw.get("telefonoDestinatario"), flex.get("tel")):
        if not value:
            continue
        try:
            phone = normalize_phone(text(value))
        except ValueError:
            continue
        if len(set(phone[-8:])) > 1:
            return phone
    return ""


def driver_key(row, raw):
    raw_driver = text(raw.get("distribuidor"))
    dni, name = _parse_distributor_text(raw_driver)
    name = text(raw.get("distribuidor_apellido_nombre")) or name
    code = text(raw.get("distribuidor_codigo"))
    if re.fullmatch(r"\d{7,8}[AP]?", code, re.I):
        code_dni = code.rstrip("aApP")
        if dni and code_dni != dni:
            return None
        dni = code_dni
    route_words, words = sorted(_tokens(row.driver)), sorted(_tokens(name))
    if not words or words != route_words or (not dni and len(set(words)) < 2):
        return None
    return dni, name


def update_status(row, raw):
    row.verified = False
    if not isinstance(raw, dict) or text(raw.get("id") or raw.get("retiro_id")) != row.guide:
        row.current, row.status = 0, "Sin verificar"
        row.note = "No pude validar la guía"
        return
    state = raw.get("estado")
    state = state if isinstance(state, dict) else {}
    name = text(raw.get("estado_nombre") or state.get("nombre"))
    code = text(raw.get("codigo_estado") or state.get("codigo"))
    identifier = text(raw.get("estado_id") or state.get("id"))
    known = {state_id(name), state_id(code=code)}
    if identifier.isdigit():
        known.add(int(identifier))
    known.discard(0)
    if len(known) > 1:
        row.current, row.status = 0, "Estados inconsistentes"
        row.note = "Revisá el estado en Epresis"
        return
    row.current = next(iter(known), 0)
    row.status = RETURNED.get(row.current) or name or code or ISSUES.get(row.current, "Sin verificar")
    row.verified = bool(name or code or row.current)
    if not row.verified:
        row.note = "No pude verificar el estado"
    if not row.verified or row.delivery in ("sent", "sending", "unconfirmed"):
        return
    row.seller = night.seller_name(raw) or text(raw.get("nombre_fantasia")) or row.seller
    if row.module == RETURNS:
        if row.address in ("", "-", "—"):
            row.address = text(_details_from_row(raw, row.guide).get("domicilio"))
            street = text(raw.get("comprador_calle"))
            number = text(raw.get("comprador_altura"))
            if street and row.address in ("", street, "-", "—"):
                row.address = f"{street} {number}".strip()
        if row.address in ("-", "—"):
            row.address = ""
        if row.seller in ("-", "—"):
            row.seller = ""
    row.receipt = text(raw.get("remito")) or row.receipt
    if row.module == ADDRESS:
        row.customer = text(raw.get("comprador_apellido_nombre")) or row.customer
        row.phone = customer_phone(raw)


async def guide_rows(api, guides, progress):
    data = {}
    for offset in range(0, len(guides), 24):
        batch = guides[offset:offset+24]
        progress(f"Verificando guías en Epresis · {offset+1} a {offset+len(batch)} de {len(guides)}")
        result = await ordered_map(batch, lambda g: _filter_guide(api, g), concurrency=4)
        data.update(zip(batch, result))
    return data


async def drivers(browser, api, rows, raw, progress):
    groups = defaultdict(list)
    for row in rows:
        if not row.verified or row.issue != row.current or row.note or not row.present:
            continue
        if row.delivery not in ("", "not_sent"):
            continue
        key = driver_key(row, raw[row.guide])
        if not key:
            row.note = "Revisá el distribuidor de la guía"
            continue
        groups[key].append(row)

    async def find(key):
        dni, name = key
        candidates = await _related_distributor_rows(browser.context, api.settings, api.csrf, dni, name, LOG)
        return related_phones(dni, name, candidates)

    if groups:
        progress(f"Buscando teléfonos de {len(groups)} distribuidores…")
        for key, result in zip(groups, await ordered_map(list(groups), find)):
            for row in groups[key]:
                if isinstance(result, BaseException) or not result:
                    row.note = "Sin teléfono verificado"
                elif len(result) != 1:
                    row.note = "Varios teléfonos posibles"
                else:
                    row.phone = result[0]["normalizado"]
                    row.identity = key[0] or " ".join(sorted(_tokens(key[1])))


async def buyer_form_phone(page, api, guide):
    try:
        await page.goto(api.base + "guias/editar-guia-v2/show/" + guide,
                        wait_until="domcontentloaded", timeout=15000)
        if page.url.rstrip("/").endswith("/show/" + guide):
            buyer = await _label_buyer_form(page)
            return customer_phone({"comprador_celular": buyer.get("telefono")})
    except Exception:
        return ""
    return ""


async def addresses(browser, api, rows, progress):
    missing = [r for r in rows if r.verified and r.current == 48 and not r.phone
               and r.present and not r.note and r.delivery in ("", "not_sent")]
    images = {}
    if not missing:
        return images
    progress("Revisando los datos de destino y los códigos QR…")
    page = await browser.context.new_page()
    try:
        orders = {}
        for row in missing:
            row.phone = await buyer_form_phone(page, api, row.guide)
            if not row.phone:
                orders[row.guide] = night.Order(row.guide, row.receipt, 48)
        keys = list(orders)
        for pos in range(0, len(keys), 24):
            batch = {g: orders[g] for g in keys[pos:pos+24]}
            try:
                await night.labels(page, api.base, batch)
            except Exception:
                continue
        for row in missing:
            if row.phone:
                continue
            order = orders[row.guide]
            row.qr = order.kind
            if order.kind == night.FLEX and order.image:
                images[row.key] = order.image
                row.note = "Sin teléfono · escaneá el QR"
            elif order.kind == night.ECOM:
                row.note = "Sin teléfono ni QR Flex"
            else:
                row.note = "Sin teléfono · QR sin verificar"
        return images
    finally:
        await page.close()


async def refresh(browser, ledger, module, start, end, progress, *, tracking_only=False):
    previous = {r.key: r for r in ledger.read(module, start, end)}
    if tracking_only:
        rows = list(previous.values())
        for r in rows:
            if r.note in ("No pude validar la guía", "No pude verificar el estado", "Revisá el estado en Epresis"):
                r.note = ""
    else:
        rows = await incidents(browser, module, start, end, progress)
        for i, row in enumerate(rows):
            prior = previous.pop(row.key, None)
            if prior and prior.delivery in ("sent", "sending", "unconfirmed"):
                prior.present = True
                prior.note = ""
                rows[i] = prior
        # La incidencia puede desaparecer del tablero al devolverse. Seguirla por guía.
        for prior in previous.values():
            prior.present = False
            prior.note = ""
            rows.append(prior)
    images = {}
    if rows:
        api = await browser.guides()
        raw = await guide_rows(api, list(dict.fromkeys(r.guide for r in rows)), progress)
        for row in rows:
            update_status(row, raw[row.guide])
        if not tracking_only:
            today = [r for r in rows if r.day == operation_date().isoformat()]
            if module == RETURNS:
                await drivers(browser, api, today, raw, progress)
            else:
                images = await addresses(browser, api, today, progress)
        ledger.save(rows)
    return ledger.read(module, start, end), images
