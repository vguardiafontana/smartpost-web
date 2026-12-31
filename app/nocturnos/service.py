from contextvars import ContextVar
import base64
import io
import json
import logging
from dataclasses import dataclass

import keyring
import zxingcpp
from PIL import Image
from playwright.async_api import async_playwright

from app.cambio_estado_v2.service import change_states_v2
from app.core.config import load_config
from datetime import datetime, date
from collections import defaultdict
import asyncio
from app.descarga.session import report_session
from app.etiquetas.service import url_etiquetas

LOG = logging.getLogger("SmartPost.Nocturnos")
VAULT = "SmartPost.CloverBI"
web_clover = ContextVar("web_clover", default=None)
web_exports = ContextVar("web_exports", default=None)
DOOR, ROUTE, POD = 204, 70, 39
STATES = {DOOR: "En la puerta", ROUTE: "En ruta", POD: "POD · Entregada"}
FLEX, ECOM, UNKNOWN = "Flex", "Ecommerce", "Sin verificar"


class NightError(RuntimeError):
    pass


async def clover(start, end, service, credentials=None, *, session=None):
    if end < start:
        raise NightError("Revisá el rango de fechas de Clover.")
    if web_clover.get() is not None:
        email, password = web_clover.get()
    elif credentials:
        email, password = credentials
    else:
        email = keyring.get_password(VAULT, "cuenta")
        password = email and keyring.get_password(VAULT, email)
    if not email or not password:
        raise NightError("Tocá Vincular Clover BI e ingresá tu cuenta.")
    async with async_playwright() as p:
        api = await p.request.new_context(base_url="https://smartpost.askcloverbi.com/api/")
        try:
            params = dict(fechaDesde=start.isoformat(), fechaHasta=end.isoformat(),
                          tipo=service, corte="23:59", corteDesde="00:00")
            cache = session if session is not None else {}
            token = cache.get("token") if not credentials and cache.get("email") == email else None
            for attempt in range(2):
                if not token:
                    auth = await api.post("auth/login", data={"email": email, "password": password},
                                          max_redirects=0, timeout=15000)
                    if not auth.ok or not (token := (await auth.json()).get("token")):
                        raise NightError("No pude iniciar sesión. Revisá tu cuenta en Vincular Clover BI.")
                response = await api.get("nocturno/metricas", params=params, max_redirects=0,
                                         headers={"Authorization": "Bearer " + token}, timeout=20000)
                if response.status == 401 and attempt == 0:
                    cache.clear()
                    token = None
                    continue
                if not response.ok:
                    raise NightError(f"Clover respondió con error {response.status}. Volvé a consultar.")
                break
            cache.update(email=email, token=response.headers.get("x-sesion-renovada") or token)
            data = (await response.json())["porEstado"]
            if not isinstance(data, list):
                raise NightError("Clover no devolvió el detalle de estados.")
            counts = {int(r["estado_id"]): int(r["cantidad"]) for r in data}
            if credentials:
                keyring.set_password(VAULT, email, password)
                keyring.set_password(VAULT, "cuenta", email)
            return counts.get(DOOR, 0), counts.get(ROUTE, 0)
        finally:
            await api.dispose()


@dataclass
class Order:
    guide: str
    receipt: str
    state: int
    kind: str = UNKNOWN
    image: bytes = b""
    detail: str = ""

    address: str = ""
    customer: str = ""
    agent: str = ""
    label_text: str = ""
    service: str = "FLEX"
    day: date | None = None
    target: int | None = None
    submitted: bool = False
    seller: str = ""

    def editable(self):
        return self.kind in (FLEX, ECOM) and not self.submitted

    def propose(self):
        if self.editable() and self.state == DOOR:
            self.target = POD if self.kind == FLEX else ROUTE


TARGETS = {POD: "POD entregada", 117: "Reprogramación", 127: "Primera visita", ROUTE: "En ruta"}
ALL = "flex,ecommerce,ecommerce2448"
SERVICES = {"flex": "FLEX", "ecommerce": "SM", "ecommerce2448": "24-48"}
SERVICE_IDS = {"flex": "10", "ecommerce": "8"}


def seller_name(row):
    client = row.get("cliente")
    data = client if isinstance(client, dict) else {}
    flex = row.get("dato_flex")
    for name in (data.get("empresa"), data.get("nombre_fantasia"), client,
                 row.get("cliente_nombre"), row.get("empresa_cliente"), row.get("cliente_empresa"),
                 row.get("clienteEmpresa"), row.get("nombreCliente"), row.get("seller"),
                 flex.get("tienda") if isinstance(flex, dict) else None, row.get("empresa")):
        if isinstance(name, str) and name.strip() not in ("", "-", "—"):
            return name.strip()
    return ""


async def orders(api, start, end, service, states):
    if end < start or service not in (*SERVICES, ALL) or not states or not set(states) <= {DOOR, ROUTE}:
        raise NightError("Revisá las fechas, el servicio y el estado.")
    span = f"{start:%d/%m/%Y} - {end:%d/%m/%Y}"
    result, seen = {}, set()
    while True:
        overrides = {"limit": "100", "offset": str(len(seen)), "servicio_id": SERVICE_IDS.get(service, "")}
        pairs = [(k, overrides.get(k, v)) for k, v in api.make_visits_payload(span, states, False)]
        data = await api._post_pairs(api.settings["filter_path"], pairs, "filtrar guías nocturnas")
        rows = data["rows"]
        for row in rows:
            state = {"ATD": DOOR, "RC": ROUTE}.get(row.get("codigo_estado"))
            guide = str(row["id"])
            code = row.get("servicio_codigo")
            day = datetime.strptime(row["fecha_ingreso_planta"][:10], "%d/%m/%Y").date()
            if (not guide.isdigit() or guide in seen or state not in states or not start <= day <= end):
                raise NightError("La lista cambió o no coincide con los filtros. Volvé a buscar.")
            seen.add(guide)
            if code not in SERVICES.values() or (service != ALL and code != SERVICES[service]):
                continue
            address = row.get("domicilio") or " ".join(str(row.get(k) or "") for k in
                                                    ("comprador_calle", "comprador_altura"))
            result[guide] = Order(guide, str(row.get("remito") or "").strip(), state,
                                  address=str(address).strip(), service=code, day=day,
                                  seller=seller_name(row),
                                  agent=str(row.get("guia_agente") or ""),
                                  customer=str(row.get("comprador_apellido_nombre") or ""))
        if not data.get("has_more") and len(seen) >= int(data["total"]):
            return result
        if not rows:
            raise NightError("Epresis devolvió una lista incompleta. Volvé a buscar.")


# Cada bloque contiene el QR vectorial y el código de barras de la guía.
_IMAGES = """async ()=>Promise.all(Array.from(document.querySelectorAll('#labels-container .box'),async box=>{
 const images=Array.from(box.querySelectorAll('img')).filter(i=>i.src.startsWith('data:'));
 return Promise.all(images.map(async im=>{
 await im.decode();
 if(im.naturalWidth!==im.naturalHeight)return im.src;
 const c=document.createElement('canvas'); c.width=c.height=840;c.getContext('2d').drawImage(im,0,0,840,840);return c.toDataURL()
 }))
}))"""


def classify(version, text, order):
    if version == 1 and text == order.guide:
        return ECOM
    if version >= 5:
        try:
            value = json.loads(text)
        except ValueError:
            return UNKNOWN
        if (isinstance(value, dict) and {"id", "sender_id", "hash_code", "security_digit"} <= value.keys()
                and order.receipt and str(value["id"]) == order.receipt):
            return FLEX
    return UNKNOWN


def read_box(images):
    bars, qrs = [], []
    for src in images:
        raw = base64.b64decode(src.split(",", 1)[1])
        with Image.open(io.BytesIO(raw)) as im:
            code = zxingcpp.read_barcode(im)
        if code and code.format == zxingcpp.BarcodeFormat.Code39:
            bars.append(code.text)
        elif code and code.format == zxingcpp.BarcodeFormat.QRCode:
            qrs.append((int(code.extra["Version"]), code.text, raw))
    if len(bars) == 1:
        return bars[0], qrs[0] if len(qrs) == 1 else None


async def labels(page, base, batch):
    await page.goto(url_etiquetas(base, list(batch)), wait_until="domcontentloaded", timeout=45000)
    await page.wait_for_function(
        "n=>document.querySelectorAll('#labels-container .box').length >= n",
        arg=len(batch), timeout=45000)
    # El QR y el código de barras salen del mismo bloque, sin capturar la página.
    boxes = await page.evaluate(_IMAGES)
    texts = await page.locator("#labels-container .box").all_inner_texts()
    seen = set()
    for images, text in zip(boxes, texts, strict=True):
        try:
            pair = read_box(images)
        except (ValueError, OSError, KeyError, TypeError):
            continue
        if not pair or pair[0] not in batch:
            continue
        guide, qr = pair
        order = batch[guide]
        if guide in seen:
            order.kind, order.image, order.label_text = UNKNOWN, b"", ""
            continue
        seen.add(guide)
        order.label_text = text
        if qr:
            order.kind = classify(qr[0], qr[1], order)
            order.image = qr[2]


async def analyze(start, end, service, states, progress):
    async with report_session(load_config(), LOG, False) as browser:
        api = await browser.guides()
        found = await orders(api, start, end, service, states)
        guides = list(found)
        if not guides:
            return []
        page = await browser.context.new_page()
        for pos in range(0, len(guides), 24):
            batch = {g: found[g] for g in guides[pos:pos+24]}
            progress(f"Leyendo etiquetas {pos+1} a {pos+len(batch)} de {len(guides)}…")
            try:
                await labels(page, api.base, batch)
            except Exception:
                for row in batch.values():
                    if not row.image:
                        row.detail = "No pude cargar la etiqueta. Volvé a buscar."
    for row in found.values():
        if row.kind == UNKNOWN and not row.detail:
            row.detail = "Revisá el QR y la guía en Epresis."
        row.propose()
    return list(found.values())


async def consult(start, end, service, states, progress):
    # Una caída en una fuente no debe sustituir métricas ni ocultar la otra.
    return await asyncio.gather(clover(start, end, service),
                                analyze(start, end, service, states, progress),
                                return_exceptions=True)


async def apply_changes(selected):
    by_day = defaultdict(list)
    for row in selected:
        if (not row.editable() or row.target not in TARGETS or row.target == row.state
                or not row.day or row.service not in SERVICES.values() or row.state not in (DOOR, ROUTE)):
            raise NightError("Hay guías sin verificar o sin un cambio válido.")
        by_day[row.day].append(row)
    if not selected or len({r.guide for r in selected}) != len(selected):
        raise NightError("Revisá la selección de guías.")
    results = []
    cfg = load_config()
    for day, batch in by_day.items():
        groups = defaultdict(list)
        for row in batch:
            groups[row.target].append(row.guide)
        changes = [{"state_id": target, "identifiers": ids} for target, ids in groups.items()]
        expected = {r.guide: (r.receipt, r.service, "ATD" if r.state == DOOR else "RC") for r in batch}
        results.extend(await change_states_v2(cfg, changes, LOG, selected_date=day, night_receipts=expected))
    return results
