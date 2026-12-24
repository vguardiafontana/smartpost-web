from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
import html
import re
from pathlib import Path
from typing import Any

from playwright.async_api import async_playwright

from app.mensajes_choferes.telefonos import primer_valido
from app.busqueda_guias.distributor_profiles import documento, related_phones
from app.core.runtime_paths import chromium_options
from app.core.dates import operation_date
from app.core.config import epresis_settings, resolve_path
from app.descarga.epresis_api import EpresisAPI
from app.core.async_utils import ordered_map
from app.etiquetas.preparacion import altura_valida, direccion_etiqueta
from app.cambio_estado.service import (
    _guide_info,
    ResolvedGuide,
    _filter_guide,
    _resolve_one,
    _get_nested,
)


def extract_identifiers(text: str) -> list[str]:
    """Sólo Búsqueda de guías admite códigos cortos. Conserva ceros iniciales."""
    text = re.sub(r"(?<!\d)(?:\d{1,2}[-/]\d{1,2}[-/]\d{4}|\d{4}[-/]\d{1,2}[-/]\d{1,2})(?!\d)", " ", text or "")
    return list(dict.fromkeys(re.findall(r"(?<!\d)\d{4,20}(?!\d)", text)))


def _s(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return ""
    return str(value).strip()


def _first(*values: Any) -> str:
    for value in values:
        text = _s(value)
        if text:
            return text
    return ""


def _unwrap_excel(value: Any) -> str:
    s = _s(value)
    m = re.fullmatch(r'=\"(.*)\"', s, flags=re.S)
    return m.group(1) if m else s


def _norm(value: str) -> str:
    import unicodedata
    s = unicodedata.normalize("NFKD", str(value or ""))
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return re.sub(r"[^A-Z0-9]+", " ", s.upper()).strip()






def _excel_text(value: Any) -> str:
    """Texto estable para valores numéricos de planillas (evita 1130029545.0)."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else str(value).strip()
    return str(value).strip()


def _distributor_from_excel_values(headers: list[Any], values: list[Any]) -> dict[str, str]:
    """Mapea una fila del Excel completo de Distribuidores por nombre de columna.

    El export real de Epresis usa `codigo` (ej. 45823637P) como identificador
    del distribuidor y expone `telefono` y `celular` como columnas separadas.
    """
    hmap = {_norm(_excel_text(h)).replace(" ", "_").lower(): i for i, h in enumerate(headers)}

    def val(*names: str) -> str:
        for name in names:
            key = _norm(name).replace(" ", "_").lower()
            idx = hmap.get(key)
            if idx is not None and idx < len(values):
                text = _excel_text(values[idx])
                if text:
                    return text
        return ""

    codigo = val("codigo", "dni", "documento")
    dni = documento({"codigo": codigo, "dni": val("dni"), "documento": val("documento")})
    telefono = val("telefono", "telefono_1", "tel")
    celular = val("celular", "movil", "mobile")
    nombre = val("nombre")
    apellido = val("apellido")
    return {
        "codigo": codigo,
        "dni": dni,
        "nombre": nombre,
        "apellido": apellido,
        "telefono": telefono,
        "celular": celular,
        "phone": primer_valido(celular, telefono),
        "name": " ".join(x for x in (nombre, apellido) if x).strip(),
    }


class DistributorIndex(dict):
    def __init__(self):
        super().__init__()
        self.records = []

    def __bool__(self):
        return bool(self.records)

    def add(self, item):
        self.records.append(item)
        dni = re.sub(r'\D', '', item.get('dni', ''))
        if dni:
            if dni in self:
                item['ambiguous'] = '1'
            self[dni] = item


def _read_distributor_excel_index(path: Path, logger) -> dict[str, dict[str, str]]:
    return _read_distributor_xls_bytes(path.read_bytes(), logger)


def _read_distributor_xls_bytes(body: bytes, logger) -> dict[str, dict[str, str]]:
    """Lee el mismo padrón de escritorio en Render, sin depender de Excel."""
    import xlrd
    import io
    from xlrd.compdoc import CompDocError

    try:
        workbook = xlrd.open_workbook(file_contents=body, logfile=io.StringIO())
    except CompDocError as exc:
        # Algunos XLS de Epresis repiten sectores del flujo Workbook.
        # La lectura tolerante sólo se usa para este error de la estructura OLE.
        if not str(exc).startswith("Workbook corruption: seen["):
            raise
        workbook = xlrd.open_workbook(file_contents=body, logfile=io.StringIO(),
                                      ignore_workbook_corruption=True)
        logger.info('[BUSQUEDA] Padrón recuperado con lectura compatible de XLS.')

    try:
        sheet = workbook.sheet_by_index(0)
        if not sheet.nrows:
            return {}
        headers = sheet.row_values(0)
        index = DistributorIndex()
        for i in range(1, sheet.nrows):
            item = _distributor_from_excel_values(headers, sheet.row_values(i))
            index.add(item)
        logger.info('[BUSQUEDA] Excel de distribuidores cargado: %s registros.', len(index))
        return index
    finally:
        workbook.release_resources()


async def _download_distributor_excel_index(page, context, settings: dict, logger) -> dict[str, dict[str, str]]:
    """Descarga una sola vez el Excel completo de distribuidores y arma un índice por DNI.

    El endpoint ``/distribuidores/excelDistribuidores`` devuelve HTTP 405 ante un GET
    directo. En Epresis la exportación correcta se dispara desde el botón
    ``#expor-excel`` de la grilla, por lo que primero reproducimos ese click real con
    Playwright. Como respaldo probamos POST autenticado al mismo endpoint.
    """
    base = settings["base_url"].rstrip("/")
    list_url = base + "/distribuidores/lista-distribuidores"
    path = str(settings.get("distributor_excel_path") or "/distribuidores/excelDistribuidores")
    url = base + path
    async def read_body(body: bytes) -> dict[str, dict[str, str]]:
        if not body or not body.startswith(bytes.fromhex("D0CF11E0A1B11AE1")):
            return {}
        return _read_distributor_xls_bytes(body, logger)

    try:
        # Camino principal: exactamente la acción que hace el operador en la web.
        await page.goto(list_url, wait_until="domcontentloaded", timeout=int(settings.get("request_timeout_ms", 30000)))
        button = page.locator("#expor-excel")
        if await button.count():
            try:
                async with page.expect_download(timeout=int(settings.get("request_timeout_ms", 30000))) as info:
                    await button.first.click(timeout=5000)
                download = await info.value
                body = Path(await download.path()).read_bytes()
                index = await read_body(body)
                if index:
                    logger.info("[BUSQUEDA] Excel distribuidores descargado desde el botón EXPORTAR COMPLETO A EXCEL.")
                    return index
                logger.warning("[BUSQUEDA] El botón de exportación descargó un archivo, pero no era un XLS clásico válido.")
            except Exception as exc:
                logger.warning("[BUSQUEDA] No pude descargar Excel con #expor-excel: %s", exc)

        # Respaldo: la ruta rechaza GET (405) pero algunas instalaciones aceptan POST.
        try:
            response = await context.request.post(
                url,
                headers={"Referer": list_url},
                timeout=int(settings.get("request_timeout_ms", 30000)),
            )
            if response.ok:
                index = await read_body(await response.body())
                if index:
                    logger.info("[BUSQUEDA] Excel distribuidores descargado por POST autenticado.")
                    return index
            else:
                logger.warning("[BUSQUEDA] Excel distribuidores por POST: HTTP %s", response.status)
        except Exception as exc:
            logger.warning("[BUSQUEDA] Falló respaldo POST del Excel distribuidores: %s", exc)
        return {}
    except Exception as exc:
        logger.warning("[BUSQUEDA] No pude descargar/leer el Excel completo de distribuidores: %s", exc)
        return {}


def _distributor_id_from_url(url: str) -> str:
    m = re.search(r"/distribuidores/show/(\d+)(?:[/?#]|$)", _s(url), flags=re.I)
    return m.group(1) if m else ""


async def _extract_distributor_reference(page) -> dict[str, str]:
    """Obtiene el enlace real del distribuidor desde el show de la guía.

    En Epresis el nombre del distribuidor es un <a> que apunta a
    /distribuidores/show/<ID>. Ese ID es más estable que intentar inferirlo
    desde el texto visible o desde la grilla.
    """
    data = await page.evaluate(
        r"""() => {
          const clean = s => (s || '').toString().replace(/\s+/g, ' ').trim();
          const anchors = [...document.querySelectorAll('a[href*="/distribuidores/show/"]')];
          if (!anchors.length) return null;
          let best = anchors.find(a => {
            const root = a.closest('tr,.form-group,.row,td,div') || a.parentElement;
            return /distribuidor/i.test(clean(root?.innerText || root?.textContent));
          }) || anchors[0];
          const href = best.href || best.getAttribute('href') || '';
          const text = clean(best.innerText || best.textContent || '');
          const m = href.match(/\/distribuidores\/show\/(\d+)/i);
          return { url: href, id: m ? m[1] : '', name: text };
        }"""
    )
    return {str(k): _s(v) for k, v in (data or {}).items()}


async def _scrape_distributor_show(page, url: str, timeout_ms: int) -> dict[str, str]:
    """Lee nombre/DNI/teléfono/celular desde la ficha real del distribuidor."""
    if not url:
        return {}
    await page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
    labeled = await _scrape_labeled_values(page)
    extra = await page.evaluate(
        r"""() => {
          const clean=s=>(s||'').toString().replace(/\s+/g,' ').trim();
          const norm=s=>clean(s).normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLowerCase();
          const out={};
          const wanted=['telefono','celular','dni','nombre','apellido'];
          for (const el of document.querySelectorAll('th,td,label,strong,b,dt,span,div,p')) {
            const key=norm(el.innerText||el.textContent).replace(/[:*]+$/,'').trim();
            if (!wanted.includes(key)) continue;
            let val='';
            const tr=el.closest('tr');
            if (tr) {
              const cells=[...tr.querySelectorAll(':scope > th,:scope > td')];
              const idx=cells.indexOf(el.closest('th,td'));
              if (idx>=0 && cells[idx+1]) val=clean(cells[idx+1].innerText||cells[idx+1].textContent);
            }
            if (!val) {
              const parent=el.parentElement;
              if (parent) {
                const candidates=[...parent.children].filter(x=>x!==el);
                val=clean(candidates.map(x=>x.value ?? x.innerText ?? x.textContent).find(Boolean));
              }
            }
            if (val && !out[key]) out[key]=val;
          }
          return out;
        }"""
    )
    merged = {**{str(k): str(v) for k, v in (labeled or {}).items()}, **{str(k): str(v) for k, v in (extra or {}).items()}}
    telefono = _first(_pick_labeled(merged, "Teléfono", "Telefono", "Tel."), merged.get("telefono"))
    celular = _first(_pick_labeled(merged, "Celular", "Móvil", "Movil"), merged.get("celular"))
    phone = primer_valido(celular, telefono)
    dni = _first(_pick_labeled(merged, "DNI", "Documento"), merged.get("dni"))
    name = " ".join(x for x in [
        _first(_pick_labeled(merged, "Nombre"), merged.get("nombre")),
        _first(_pick_labeled(merged, "Apellido"), merged.get("apellido")),
    ] if x).strip()
    return {"phone": phone, "telefono": telefono, "celular": celular, "dni": dni, "name": name}


def _deep_values(obj: Any, *names: str) -> list[Any]:
    """Busca claves por nombre normalizado en cualquier nivel del JSON."""
    wanted = {_norm(n).replace(" ", "") for n in names if n}
    out: list[Any] = []

    def walk(cur: Any):
        if isinstance(cur, dict):
            for key, value in cur.items():
                nk = _norm(str(key)).replace(" ", "")
                if nk in wanted and value not in (None, "", [], {}):
                    out.append(value)
                walk(value)
        elif isinstance(cur, list):
            for item in cur[:100]:
                walk(item)

    walk(obj)
    return out


def _deep_first(obj: Any, *names: str) -> str:
    for value in _deep_values(obj, *names):
        text = _s(value)
        if text:
            return text
    return ""


def _service_text(row: dict) -> str:
    servicio = row.get("servicio") if isinstance(row.get("servicio"), dict) else {}
    datos = row.get("datos_envios") if isinstance(row.get("datos_envios"), dict) else {}
    value = _first(
        servicio.get("nombre"), servicio.get("descripcion"),
        row.get("servicio_nombre"),
        row.get("servicio") if not isinstance(row.get("servicio"), dict) else "",
        row.get("tipo_servicio"), datos.get("tipoServicio"),
        row.get("canal"), _deep_first(row, "servicioNombre", "servicio_desc", "descripcionServicio"),
    )
    if _norm(value) in {"MFLEX", "MERCADO FLEX"}:
        return "FLEX"
    if value:
        return value
    return _first(row.get("servicio_id"), datos.get("servicio_id"))

def _pick_labeled(mapping: dict[str, str], *names: str) -> str:
    nm = {_norm(k): _s(v) for k, v in (mapping or {}).items()}
    for name in names:
        target = _norm(name)
        if target in nm and nm[target]:
            return nm[target]
    for name in names:
        target = _norm(name)
        for key, value in nm.items():
            if target and target in key and value:
                return value
    return ""


async def _scrape_labeled_values(page) -> dict[str, str]:
    data = await page.evaluate(
        r"""() => {
          const out = {};
          const clean = s => (s || '').toString().replace(/\s+/g, ' ').trim();
          const put = (k,v) => { k=clean(k).replace(/[:*]+$/,'').trim(); v=clean(v); if(k && v && !out[k]) out[k]=v; };
          const textOf = el => {
            if (!el) return '';
            if (el.tagName === 'SELECT') {
              const opt = el.options && el.selectedIndex >= 0 ? el.options[el.selectedIndex] : null;
              return clean((opt && opt.textContent) || el.value);
            }
            return clean(el.value ?? el.innerText ?? el.textContent);
          };
          document.querySelectorAll('label').forEach(label => {
            const key = clean(label.innerText || label.textContent);
            let ctl = label.htmlFor ? document.getElementById(label.htmlFor) : null;
            if (!ctl) {
              let root = label.parentElement;
              for (let i=0; root && i<5 && !ctl; i++, root=root.parentElement) ctl = root.querySelector('input,select,textarea');
            }
            let val = textOf(ctl);
            if (!val && label.parentElement) {
              const copy = label.parentElement.cloneNode(true);
              copy.querySelectorAll('label').forEach(x => x.remove());
              val = clean(copy.innerText || copy.textContent);
            }
            put(key,val);
          });
          document.querySelectorAll('tr').forEach(tr => {
            const cells = [...tr.querySelectorAll(':scope > th,:scope > td')].map(x=>clean(x.innerText||x.textContent));
            if (cells.length === 2) put(cells[0], cells[1]);
          });
          document.querySelectorAll('dt').forEach(dt => { const dd=dt.nextElementSibling; if(dd && dd.tagName==='DD') put(dt.innerText,dd.innerText); });
          document.querySelectorAll('.form-group,.row').forEach(root => {
            const label=root.querySelector('label,.control-label,strong,b');
            if(!label) return;
            let value=root.querySelector('input,select,textarea');
            let val=textOf(value);
            if(!val){
              const candidates=[...root.querySelectorAll('p,span,div,td')].filter(x=>x!==label && !x.contains(label));
              val=clean(candidates.map(x=>x.innerText||x.textContent).find(Boolean));
            }
            put(label.innerText||label.textContent,val);
          });
          document.querySelectorAll('input,select,textarea').forEach(el => {
            const key = clean(el.getAttribute('name') || el.getAttribute('id') || el.getAttribute('placeholder'));
            put(key,textOf(el));
          });
          return out;
        }"""
    )
    return {str(k): str(v) for k, v in (data or {}).items()}


def _strip_html(value: Any) -> str:
    """Convierte una celda HTML simple en texto visible."""
    text = re.sub(r"<[^>]+>", " ", _s(value))
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def _distributor_from_cells(cells: list[Any]) -> dict[str, str]:
    """Mapea las columnas reales de /distribuidores/lista-distribuidores.

    Orden observado en Epresis:
      0 id, 1 código/DNI+P, 2 foto, 3 nombre, 4 apellido, 5 DNI,
      6 nacimiento, 7 empresa, 8 zona, 9 -, 10 teléfono, 11 celular,
      12 email, ...
    """
    vals = [_strip_html(v) for v in cells]
    if len(vals) < 6:
        return {}
    def at(i: int) -> str:
        return vals[i] if i < len(vals) else ""
    telefono = at(10)
    celular = at(11)
    return {
        "id": at(0),
        "codigo": at(1),
        "nombre": at(3),
        "apellido": at(4),
        "dni": at(5) or re.sub(r"\D", "", at(1)),
        "telefono": telefono,
        "celular": celular,
        "email": at(12),
    }


def _distributor_from_html_row(row_html: str) -> dict[str, str]:
    cells = re.findall(r"<td\b[^>]*>(.*?)</td>", _s(row_html), flags=re.I | re.S)
    return _distributor_from_cells(cells) if cells else {}


def _extract_distributor_phone(row: Any) -> str:
    """Extrae teléfono/celular aun cuando Epresis anida o devuelve filas HTML."""
    if isinstance(row, str):
        parsed = _distributor_from_html_row(row)
        return primer_valido(parsed.get("celular"), parsed.get("telefono"))
    if isinstance(row, (tuple, list)) and row and not any(isinstance(v, (dict, list)) for v in row):
        parsed = _distributor_from_cells(list(row))
        return primer_valido(parsed.get("celular"), parsed.get("telefono"))
    if not isinstance(row, (dict, list)):
        return ""

    exact_keys = {
        "telefono", "telefono1", "telefono2", "tel", "phone", "telefono_celular",
        "celular", "cel", "movil", "mobile", "whatsapp", "telefono_contacto",
        "celular_contacto", "nro_telefono", "numero_telefono",
    }
    candidates: list[str] = []

    def walk(obj: Any):
        if isinstance(obj, dict):
            for key, value in obj.items():
                nk = _norm(str(key)).replace(" ", "_").lower()
                if nk in exact_keys or any(token in nk for token in ("telefono", "celular", "movil", "phone", "whatsapp")):
                    text = _s(value)
                    if text and any(ch.isdigit() for ch in text):
                        candidates.append(text)
                if isinstance(value, (dict, list)):
                    walk(value)
        elif isinstance(obj, list):
            for value in obj:
                walk(value)

    walk(row)
    return primer_valido(row.get("celular"), row.get("telefono"), *candidates) if isinstance(row, dict) else primer_valido(*candidates)


def _normalize_distributor_row(row: Any) -> dict:
    if isinstance(row, dict):
        # Bootstrap-table a veces guarda el HTML de la fila/celdas en un campo.
        for key in ("html", "row", "tr", "content"):
            value = row.get(key)
            if isinstance(value, str) and "<td" in value.lower():
                parsed = _distributor_from_html_row(value)
                if parsed:
                    return {**row, **{k: v for k, v in parsed.items() if v}}
        return row
    if isinstance(row, str):
        return _distributor_from_html_row(row)
    if isinstance(row, (tuple, list)):
        return _distributor_from_cells(list(row))
    return {}


def _extract_distributor_rows(data: Any) -> list[dict]:
    """Tolera rows/data/results, arrays de celdas y HTML de la tabla de distribuidores."""
    if isinstance(data, str):
        trs = re.findall(r"<tr\b[^>]*>.*?</tr>", data, flags=re.I | re.S)
        return [r for tr in trs if (r := _distributor_from_html_row(tr))]
    if isinstance(data, list):
        return [r for item in data if (r := _normalize_distributor_row(item))]
    if not isinstance(data, dict):
        return []
    for key in ("rows", "data", "results", "items"):
        value = data.get(key)
        if isinstance(value, (list, str)):
            rows = _extract_distributor_rows(value)
            if rows:
                return rows
        if isinstance(value, dict):
            nested = _extract_distributor_rows(value)
            if nested:
                return nested
    if any(k in data for k in ("dni", "nombre", "apellido", "telefono", "celular")):
        return [data]
    return []


async def _search_distributor_in_page(page, base: str, path: str, dni: str, logger, timeout_ms: int = 30000) -> dict[str, str]:
    """Busca el distribuidor usando la grilla visible real de Epresis.

    La pagina /distribuidores/lista-distribuidores usa una tabla con filtros por columna.
    Para evitar depender del endpoint interno de bootstrap-table, abrimos la pagina,
    localizamos la columna DNI por su encabezado, escribimos el DNI en su filtro y
    leemos las columnas Telefono/Celular de la fila resultante.
    """
    if not dni:
        return {}
    url = base.rstrip("/") + path
    await page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
    try:
        await page.wait_for_timeout(700)
    except Exception:
        pass

    # Detectar encabezados/inputs por texto visible, sin depender de clases minificadas.
    meta = await page.evaluate(
        r"""() => {
          const clean=s=>(s||'').replace(/\s+/g,' ').trim();
          const norm=s=>clean(s).normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLowerCase();
          const tables=[...document.querySelectorAll('table')];
          for (const table of tables) {
            const ths=[...table.querySelectorAll('thead th')];
            if (!ths.length) continue;
            const headers=ths.map(th=>norm(th.innerText||th.textContent));
            const dniIndex=headers.findIndex(t=>t==='dni' || t.includes('documento') || t.includes('dni'));
            const telIndex=headers.findIndex(t=>t==='telefono' || (t.includes('telefono') && !t.includes('celular')));
            const celIndex=headers.findIndex(t=>t.includes('celular') || t.includes('movil'));
            if (dniIndex < 0 || (telIndex < 0 && celIndex < 0)) continue;
            const dniTh=ths[dniIndex];
            let input=dniTh.querySelector('input');
            if (!input) {
              const all=[...table.querySelectorAll('thead input')];
              input=all.find(el=>{
                const ph=norm(el.getAttribute('placeholder'));
                const nm=norm(el.getAttribute('name'));
                const id=norm(el.getAttribute('id'));
                return ph.includes('dni') || nm.includes('dni') || id.includes('dni');
              }) || null;
            }
            return {found:true, dniIndex, telIndex, celIndex, hasInput:!!input};
          }
          return {found:false};
        }"""
    )
    if not meta or not meta.get("found"):
        logger.warning("[BUSQUEDA] No pude identificar columnas DNI/Telefono en la grilla de distribuidores.")
        return {}

    # Completar el filtro de DNI dentro del encabezado correspondiente.
    filtered = await page.evaluate(
        r"""(dni) => {
          const clean=s=>(s||'').replace(/\s+/g,' ').trim();
          const norm=s=>clean(s).normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLowerCase();
          for (const table of document.querySelectorAll('table')) {
            const ths=[...table.querySelectorAll('thead th')];
            const headers=ths.map(th=>norm(th.innerText||th.textContent));
            const i=headers.findIndex(t=>t==='dni' || t.includes('documento') || t.includes('dni'));
            if (i < 0) continue;
            let input=ths[i].querySelector('input');
            if (!input) {
              input=[...table.querySelectorAll('thead input')].find(el=>{
                const x=norm((el.getAttribute('placeholder')||'')+' '+(el.getAttribute('name')||'')+' '+(el.getAttribute('id')||''));
                return x.includes('dni');
              }) || null;
            }
            if (!input) return false;
            input.focus();
            const proto=Object.getPrototypeOf(input);
            const desc=Object.getOwnPropertyDescriptor(proto,'value');
            if (desc && desc.set) desc.set.call(input, dni); else input.value=dni;
            input.dispatchEvent(new Event('input',{bubbles:true}));
            input.dispatchEvent(new Event('change',{bubbles:true}));
            input.dispatchEvent(new KeyboardEvent('keyup',{key:'Enter',code:'Enter',keyCode:13,which:13,bubbles:true}));
            input.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',code:'Enter',keyCode:13,which:13,bubbles:true}));
            return true;
          }
          return false;
        }""", dni
    )
    if filtered:
        try:
            await page.wait_for_timeout(1400)
        except Exception:
            pass

    result = await page.evaluate(
        r"""(dni) => {
          const clean=s=>(s||'').replace(/\s+/g,' ').trim();
          const norm=s=>clean(s).normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLowerCase();
          const digits=s=>(s||'').replace(/\D/g,'');
          for (const table of document.querySelectorAll('table')) {
            const ths=[...table.querySelectorAll('thead th')];
            const headers=ths.map(th=>norm(th.innerText||th.textContent));
            const dniIndex=headers.findIndex(t=>t==='dni' || t.includes('documento') || t.includes('dni'));
            const telIndex=headers.findIndex(t=>t==='telefono' || (t.includes('telefono') && !t.includes('celular')));
            const celIndex=headers.findIndex(t=>t.includes('celular') || t.includes('movil'));
            if (dniIndex < 0) continue;
            for (const tr of table.querySelectorAll('tbody tr')) {
              const tds=[...tr.querySelectorAll('td')];
              if (!tds.length) continue;
              const rdni=clean(tds[dniIndex]?.innerText||tds[dniIndex]?.textContent);
              if (digits(rdni) !== digits(dni)) continue;
              const telefono=telIndex>=0 ? clean(tds[telIndex]?.innerText||tds[telIndex]?.textContent) : '';
              const celular=celIndex>=0 ? clean(tds[celIndex]?.innerText||tds[celIndex]?.textContent) : '';
              const nombre=clean(tds[3]?.innerText||tds[3]?.textContent);
              const apellido=clean(tds[4]?.innerText||tds[4]?.textContent);
              return {
                id: tr.getAttribute('data-uniqueid') || clean(tds[0]?.innerText||tds[0]?.textContent),
                dni: rdni, nombre, apellido, telefono, celular
              };
            }
          }
          return null;
        }""", dni
    )
    return result or {}


def _parse_distributor_text(value: str) -> tuple[str, str]:
    """Devuelve (dni, nombre visible) a partir del texto habitual de Epresis."""
    text = _s(value)
    if not text:
        return "", ""
    m = re.match(r"\s*(\d{6,10})[A-Z]?\s*-\s*(.+?)\s*$", text, flags=re.I)
    if m:
        name = m.group(2).strip()
        # Epresis suele mostrar APELLIDO..., NOMBRE. Lo dejamos legible sin inventar orden.
        return m.group(1), name
    dni = ""
    mdni = re.search(r"\b(\d{7,8})\s*[PA]?\b", text, flags=re.I)
    if mdni:
        dni = mdni.group(1)
        text = (text[:mdni.start()] + " " + text[mdni.end():]).strip(" ,-")
    return dni, text


def distributor_data_url(base):
    return base.rstrip('/') + '/distribuidores/distribuidoresListJSON'


async def _related_distributor_rows(context, settings, csrf, dni, name, logger):
    """Consulta perfiles por DNI y por cada parte del nombre, sin asumir su orden."""
    from app.busqueda_guias.distributor_profiles import _tokens
    base = settings['base_url'].rstrip('/')
    url = base + str(settings.get('distributor_search_path') or '/distribuidores/lista-distribuidores')
    queries = ([{'dni': dni}] if dni else []) + [{'apellido': token} for token in dict.fromkeys(_tokens(name))][:4]
    rows = []
    for query in queries:
        try:
            response = await context.request.post(distributor_data_url(base), form={
                'order': 'asc', 'limit': '100', 'offset': '0', '_token': csrf, 'estado': '1',
                'filter': json.dumps(query, ensure_ascii=False),
            }, headers={'Accept': 'application/json', 'X-Requested-With': 'XMLHttpRequest', 'Referer': url},
                timeout=int(settings.get('request_timeout_ms', 30000)))
            if not response.ok:
                continue
            try:
                data = await response.json()
            except Exception:
                data = await response.text()
            candidates = _extract_distributor_rows(data)
            total = data.get('total') if isinstance(data, dict) else None
            if len(candidates) >= 100 or (str(total).isdigit() and int(total) > len(candidates)):
                continue
            rows.extend(candidates)
            if 'dni' in query and any(documento(r) == dni and primer_valido(
                    r.get('celular'), r.get('telefono')) for r in candidates):
                break
        except Exception:
            logger.warning('[BUSQUEDA] No pude consultar un perfil alternativo de distribuidor.')
    return rows


async def _search_distributor(context, page, settings: dict, csrf: str, distributor_text: str, logger) -> dict[str, str]:
    """Busca al distribuidor en /distribuidores/lista-distribuidores y obtiene su teléfono.

    La tabla real de Epresis tiene columnas separadas Teléfono y Celular. Primero filtramos
    por DNI cuando está disponible (más preciso) y, si no devuelve filas, por apellido.
    Luego, si el JSON no expone el teléfono de forma usable, abrimos el detalle del
    distribuidor y leemos los campos visibles Teléfono/Celular como respaldo.
    """
    dni, name = _parse_distributor_text(distributor_text)
    if not distributor_text:
        return {"dni": dni, "name": name, "phone": ""}

    path = str(settings.get("distributor_search_path") or "/distribuidores/lista-distribuidores")
    base = settings["base_url"].rstrip("/")
    surname = ""
    if " - " in distributor_text:
        after = distributor_text.split(" - ", 1)[1]
        surname = after.split(",", 1)[0].strip().split()[0] if after.strip() else ""
    if not surname and name:
        surname = name.split(",", 1)[0].strip().split()[0]

    async def fetch_rows(filter_obj: dict) -> list[dict]:
        payload = {
            "limit": "20",
            "offset": "0",
            "_token": csrf,
            "estado": "1",
            "filter": json.dumps(filter_obj, ensure_ascii=False),
        }
        response = await context.request.post(
            distributor_data_url(base),
            form=payload,
            headers={
                "Accept": "application/json",
                "X-Requested-With": "XMLHttpRequest",
                "Referer": base + path,
            },
            timeout=int(settings.get("request_timeout_ms", 30000)),
        )
        if not response.ok:
            raise RuntimeError(f"HTTP {response.status}")
        try:
            data = await response.json()
        except Exception:
            data = await response.text()
        return _extract_distributor_rows(data)

    try:
        rows: list[dict] = []
        if dni:
            # La grilla permite filtrar por DNI; es preferible a apellido para evitar homónimos.
            rows = await fetch_rows({"dni": dni})
        if not rows and surname:
            rows = await fetch_rows({"apellido": surname})
        if not rows and dni:
            ui_row = await _search_distributor_in_page(
                page, base, path, dni, logger, int(settings.get("request_timeout_ms", 30000))
            )
            if ui_row:
                ui_phone = primer_valido(ui_row.get("celular"), ui_row.get("telefono"))
                ui_name = " ".join(x for x in [_s(ui_row.get("nombre")), _s(ui_row.get("apellido"))] if x).strip() or name
                if ui_phone:
                    return {"dni": _first(ui_row.get("dni"), dni), "name": ui_name, "phone": ui_phone,
                            "telefono": _s(ui_row.get("telefono")), "celular": _s(ui_row.get("celular"))}
                rows = [ui_row]
        if not rows:
            return {"dni": dni, "name": name, "phone": ""}

        matches = rows
        if dni:
            exact = [
                r for r in rows
                if re.sub(r"\D", "", _s(r.get("dni") or r.get("documento") or r.get("codigo"))) == re.sub(r"\D", "", dni)
            ]
            if exact:
                matches = exact
        row = _normalize_distributor_row(matches[0])

        rdni = documento(row)
        rname = " ".join(x for x in [_s(row.get("nombre")), _s(row.get("apellido"))] if x).strip() or name
        phone = primer_valido(
            row.get("celular"), row.get("telefono"), row.get("telefono_celular"),
            row.get("movil"), row.get("phone"), row.get("whatsapp"),
            _extract_distributor_phone(row),
        )

        # Respaldo principal: consultar la grilla visible real y leer sus columnas Telefono/Celular.
        if not phone and dni:
            try:
                ui_row = await _search_distributor_in_page(
                    page, base, path, dni, logger, int(settings.get("request_timeout_ms", 30000))
                )
                if ui_row:
                    phone = primer_valido(ui_row.get("celular"), ui_row.get("telefono"))
                    rdni = _first(ui_row.get("dni"), rdni)
                    ui_name = " ".join(x for x in [_s(ui_row.get("nombre")), _s(ui_row.get("apellido"))] if x).strip()
                    rname = ui_name or rname
                    if not row.get("id") and ui_row.get("id"):
                        row["id"] = ui_row.get("id")
            except Exception as exc:
                logger.warning("[BUSQUEDA] No pude leer la grilla visible de distribuidores para %s: %s", dni, exc)

        # Ultimo respaldo: abrir la ficha del distribuidor y leer Telefono/Celular del HTML visible.
        dist_id = _first(row.get("id"), row.get("distribuidor_id"), row.get("DT_RowId"))
        if not phone and dist_id:
            try:
                show_url = base + f"/distribuidores/show/{dist_id}"
                await page.goto(show_url, wait_until="domcontentloaded", timeout=int(settings.get("request_timeout_ms", 30000)))
                labeled = await _scrape_labeled_values(page)
                phone = primer_valido(
                    _pick_labeled(labeled, "Celular", "Móvil", "Movil"),
                    _pick_labeled(labeled, "Teléfono", "Telefono", "Tel."),
                )
            except Exception as exc:
                logger.warning("[BUSQUEDA] No pude leer la ficha del distribuidor %s: %s", dist_id, exc)

        if not phone:
            logger.warning("[BUSQUEDA] Distribuidor encontrado sin teléfono/celular: %s", distributor_text)
        return {"dni": rdni, "name": rname, "phone": phone,
                "telefono": _s(row.get("telefono")), "celular": _s(row.get("celular"))}
    except Exception as exc:
        logger.warning("[BUSQUEDA] No pude enriquecer distribuidor %s: %s", distributor_text, exc)
        return {"dni": dni, "name": name, "phone": ""}




def _photo_value_present(value: Any) -> bool:
    """Devuelve True sólo cuando un campo asociado a foto contiene evidencia usable."""
    if value is None:
        return False
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, dict):
        return any(_photo_value_present(v) for v in value.values())
    if isinstance(value, (list, tuple, set)):
        return any(_photo_value_present(v) for v in value)
    text = _s(value)
    if not text:
        return False
    norm = _norm(text)
    if norm in {"0", "NO", "FALSE", "NULL", "NONE", "SIN FOTO", "SIN FOTOS", "NO TIENE FOTO", "NO TIENE FOTOS"}:
        return False
    return True


def _photo_from_payload(payload: Any) -> bool:
    """Busca campos de foto/evidencia dentro del JSON de la guía sin confundir avatar/logo."""
    wanted = ("FOTO", "PHOTO", "IMAGEN", "IMAGE", "EVIDENCIA")
    excluded = ("DISTRIBUIDOR", "CHOFER", "PERFIL", "AVATAR", "LOGO", "CLIENTE")

    def walk(obj: Any, path: str = "") -> bool:
        if isinstance(obj, dict):
            for key, value in obj.items():
                key_norm = _norm(str(key))
                full = f"{path} {key_norm}".strip()
                if any(token in full for token in wanted) and not any(token in full for token in excluded):
                    if _photo_value_present(value):
                        return True
                if isinstance(value, (dict, list, tuple)) and walk(value, full):
                    return True
        elif isinstance(obj, (list, tuple)):
            for value in obj:
                if walk(value, path):
                    return True
        return False

    return walk(payload)


def _photo_from_labeled(labeled: dict[str, str]) -> bool:
    wanted = ("FOTO", "FOTOS", "IMAGEN", "IMAGENES", "EVIDENCIA", "EVIDENCIAS")
    excluded = ("DISTRIBUIDOR", "CHOFER", "PERFIL", "AVATAR", "LOGO")
    for key, value in (labeled or {}).items():
        nk = _norm(key)
        if any(token in nk for token in wanted) and not any(token in nk for token in excluded):
            if _photo_value_present(value):
                return True
    return False


async def _photo_from_show(page, labeled: dict[str, str]) -> bool:
    """Detecta una foto/evidencia en el show de la guía sin contar imágenes decorativas."""
    if _photo_from_labeled(labeled):
        return True
    try:
        return bool(await page.evaluate(
            r"""() => {
              const clean=s=>(s||'').toString().replace(/\s+/g,' ').trim();
              const norm=s=>clean(s).normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLowerCase();
              const photoWords=/(foto|fotos|imagen|imagenes|evidencia|evidencias|proof)/i;
              const excluded=/(logo|avatar|perfil|distribuidor|chofer)/i;
              for (const el of document.querySelectorAll('a[href],img[src],button,[data-lightbox],[data-fancybox]')) {
                const href=clean(el.getAttribute('href')||el.getAttribute('src')||'');
                const own=clean(el.innerText||el.textContent||el.getAttribute('title')||el.getAttribute('alt')||'');
                const root=el.closest('tr,.form-group,.row,.card,.panel,td,div')||el.parentElement;
                const around=clean(root?.innerText||root?.textContent||'');
                const haystack=norm(`${href} ${own} ${around}`);
                if (!photoWords.test(haystack) || excluded.test(haystack)) continue;
                const looksLikeImage=/\.(jpe?g|png|webp|gif)(?:[?#]|$)/i.test(href) || /foto|imagen|evidencia|proof/i.test(href);
                if (looksLikeImage || el.tagName==='IMG' || photoWords.test(own) || photoWords.test(around)) return true;
              }
              return false;
            }"""
        ))
    except Exception:
        return False

def _guide_date(*values) -> str:
    for value in values:
        text = _s(value)
        if not text or text == '-':
            continue
        try:
            if '/' in text:
                fmt = {10: '%d/%m/%Y', 16: '%d/%m/%Y %H:%M'}.get(len(text), '%d/%m/%Y %H:%M:%S')
                date = datetime.strptime(text, fmt)
            else:
                date = datetime.fromisoformat(text)
            if date.tzinfo:
                date = date.astimezone(timezone(timedelta(hours=-3)))
            return date.strftime('%d/%m/%Y')
        except ValueError:
            continue
    return ''


def _details_from_row(row: dict, guide: str, *, for_labels: bool = False) -> dict[str, str]:
    cliente = row.get("cliente") if isinstance(row.get("cliente"), dict) else {}
    driver = row.get("distribuidor") if isinstance(row.get("distribuidor"), dict) else {}
    driver_name = " ".join(_s(driver.get(k)) for k in ("nombre", "apellido")).strip()
    comprador = row.get("comprador") if isinstance(row.get("comprador"), dict) else {}
    datos = row.get("datos_envios") if isinstance(row.get("datos_envios"), dict) else {}
    estado = row.get("estado") if isinstance(row.get("estado"), dict) else {}

    street = _first(
        comprador.get("calle"), row.get("calle"),
        _deep_first(row, "domicilio_calle", "comprador_calle")
    )
    height = _first(comprador.get("altura"), row.get("altura"), _deep_first(row, "domicilio_altura"))
    full_address = _first(
        comprador.get("full_address"), row.get("domicilio"), row.get("comprador_domicilio"),
        _deep_first(row, "fullAddress", "direccion", "direccion_completa")
    )
    if for_labels:
        height = next((number for value in (
            comprador.get("altura"), comprador.get("numero"), row.get("altura"),
            _deep_first(row, "domicilio_altura", "comprador_altura", "direccion_numero"),
            _get_nested(row, ("dato_flex", "altura"), ("dato_flex", "street_number")),
        ) if (number := altura_valida(value)) and number != "0"), "")
        full_address = full_address or _deep_first(row, "street_address", "address_line")
    if not full_address:
        full_address = " ".join(x for x in (street, height) if x).strip()

    state_code = _first(estado.get("codigo"), row.get("estado_codigo"), _deep_first(row, "codigo_estado"))
    state_name = _first(estado.get("nombre"), row.get("estado_nombre"), _deep_first(row, "nombre_estado"))
    state_id = _first(estado.get("id"), row.get("estado_id"))
    state_text = " - ".join(x for x in (state_code, state_name) if x) or state_name or state_id

    client_text = _first(
        cliente.get("empresa"), cliente.get("nombre_fantasia"),
        row.get("cliente_nombre"), row.get("empresa_cliente"),
        row.get("cliente") if not isinstance(row.get("cliente"), dict) else "",
        _deep_first(row, "clienteEmpresa", "nombreCliente"),
    )

    return {
        "guia": _first(row.get("id"), row.get("retiro_id"), _deep_first(row, "nroGuia", "nro_guia"), guide),
        "remito": _unwrap_excel(_first(
            row.get("remito"), row.get("rto_cliente"), row.get("shipping_id"),
            _get_nested(row, ("dato_flex", "shipping_id")), _deep_first(row, "remitoCliente", "rtoCliente")
        )),
        "guia_agente": _unwrap_excel(_first(
            datos.get("guiaAgente"), row.get("guiaAgente"), row.get("guia_agente"),
            _get_nested(row, ("dato_flex", "orden_id")), _deep_first(row, "guiaAgente", "guia_agente")
        )),
        "cliente": client_text,
        "cliente_id": _first(cliente.get("id"), row.get("cliente_id")),
        "calle": street,
        "altura": height,
        "piso": _first(comprador.get("piso"), row.get("piso")),
        "dpto": _first(comprador.get("dpto"), comprador.get("departamento"), row.get("dpto")),
        "email": _first(comprador.get("email"), row.get("email_comprador")),
        "destino_observaciones": _first(comprador.get("other_info"), comprador.get("observaciones")),
        "destino_empresa": _first(comprador.get("empresa")),
        "destino_tipo_doc": _first(comprador.get("tipo_doc")),
        "destino_documento": _first(comprador.get("documento"), comprador.get("dni")),
        "destino_cuit": _first(comprador.get("cuit")),
        "destino_nro_socio": _first(comprador.get("nroSocio"), comprador.get("nro_socio")),
        "destino_autorizado": _first(comprador.get("apellido_nombre_autorizado")),
        "destino_documento_autorizado": _first(comprador.get("documento_autorizado")),
        "destino_tipo_iva": _first(comprador.get("tipo_iva")),
        "destino_fecha_servicio": _first(comprador.get("fecha_servicio")),
        "destino_hora_desde": _first(comprador.get("hora_desde")),
        "destino_hora_hasta": _first(comprador.get("hora_hasta")),
        "destino_obs1": _first(comprador.get("obs1")),
        "destino_obs2": _first(comprador.get("obs2")),
        "destino_obs3": _first(comprador.get("obs3")),
        "destino_obs4": _first(comprador.get("obs4")),
        "envio_observaciones": _first(datos.get("observaciones")),
        "servicio": _service_text(row),
        "destinatario": _first(
            comprador.get("apellido_nombre"), row.get("apellido_nombre"), row.get("nombre_comprador"),
            _get_nested(row, ("dato_flex", "nombre")), _deep_first(row, "destinatario", "nombreDestinatario")
        ),
        "domicilio": full_address,
        "localidad": _first(comprador.get("localidad"), row.get("localidad"), _get_nested(row, ("dato_flex", "localidad")), _deep_first(row, "localidadComprador")),
        "provincia": _first(comprador.get("provincia"), row.get("provincia"), _get_nested(row, ("dato_flex", "provincia")), _deep_first(row, "provinciaComprador")),
        "codigo_postal": _first(comprador.get("cp"), row.get("cp_comprador"), row.get("cp"), _get_nested(row, ("dato_flex", "cp")), _deep_first(row, "codigoPostal", "codigo_postal")),
        "telefono": _first(comprador.get("celular"), row.get("celular"), row.get("telefono"), _get_nested(row, ("dato_flex", "tel")), _deep_first(row, "telefonoDestinatario", "telefono_comprador")),
        "fecha_ingreso": _guide_date(row.get("fecha_hora"), row.get("fecha_ingreso")),
        "fecha_ultimo_estado": _guide_date(row.get("fecha_ultimo_estado"), row.get("fechaUltimoEstado")),
        "estado": state_text,
        "foto": "Sí" if not for_labels and _photo_from_payload(row) else "No",
        "distribuidor_raw": _first(row.get("distribuidor"), row.get("distribuidor_nombre"),
                                   _deep_first(row, "nombreDistribuidor"), driver_name),
        "distribuidor_celular": primer_valido(driver.get("celular"), row.get("distribuidor_celular"), row.get("celular_distribuidor")),
        "distribuidor_telefono": primer_valido(driver.get("telefono"), row.get("distribuidor_telefono"), row.get("telefono_distribuidor")),
        "guia_distribuidor_dni": documento(driver),
    }


def _merge_show(details: dict[str, str], labeled: dict[str, str]) -> dict[str, str]:
    # El show se usa sólo para completar huecos; nunca pisa datos estructurados del endpoint.
    mapping = {
        "remito": ("Rto. Cliente", "Remito", "Rto Cliente", "Remito Cliente"),
        "guia_agente": ("Guía Agente", "Guia Agente"),
        "cliente": ("Cliente", "Empresa", "Empresa Cliente"),
        "servicio": ("Servicio", "Tipo Servicio", "Canal"),
        "destinatario": ("Destinatario", "Apellido y Nombre", "Comprador", "Nombre Destinatario"),
        "localidad": ("Localidad", "Localidad/Barrio"),
        "provincia": ("Provincia",),
        "codigo_postal": ("CP", "Código postal", "Codigo postal"),
        "telefono": ("Teléfono", "Telefono", "Celular", "Teléfono destinatario", "Telefono destinatario"),
        "estado": ("Estado",),
        "distribuidor_raw": ("Distribuidor", "Distribuidor Recorrido"),
    }
    # Sólo campos explícitos del distribuidor. Teléfono y Celular solos son del comprador.
    fields = {_norm(k): _s(v) for k, v in labeled.items()}
    # Nombres exactos para no confundir el ingreso de la guía con el ingreso a planta.
    if not details.get("fecha_ingreso"):
        details["fecha_ingreso"] = _guide_date(fields.get("FECHA INGRESO"), fields.get("FECHA DE INGRESO"), fields.get("FECHA HORA"))
    if not details.get("fecha_ultimo_estado"):
        details["fecha_ultimo_estado"] = _guide_date(fields.get("FECHA ULTIMO ESTADO"), fields.get("FECHA DE ULTIMO ESTADO"))
    for key, aliases in (
        ("distribuidor_celular", ("CELULAR DISTRIBUIDOR", "CELULAR DEL DISTRIBUIDOR", "DISTRIBUIDOR CELULAR")),
        ("distribuidor_telefono", ("TEL DISTRIBUIDOR", "TELEFONO DISTRIBUIDOR", "TELEFONO DEL DISTRIBUIDOR", "DISTRIBUIDOR TELEFONO")),
    ):
        details[key] = primer_valido(details.get(key), *(fields.get(alias) for alias in aliases))
    for key, names in mapping.items():
        if not details.get(key):
            details[key] = _pick_labeled(labeled, *names)
    if not details.get("domicilio"):
        details["domicilio"] = " ".join(
            x for x in (_pick_labeled(labeled, "Calle", "Domicilio"), _pick_labeled(labeled, "Altura")) if x
        ).strip()
    return details


def _label_details(details: dict[str, str], labeled: dict[str, str]) -> dict[str, str]:
    # Exact aliases avoid picking up the sender's address or a client's number.
    fields = {_norm(key): _s(value) for key, value in labeled.items()}
    calle = _first(details.get("calle"), fields.get("COMPRADOR CALLE"),
                   fields.get("CALLE DESTINATARIO"), fields.get("CALLE"))
    altura = _first(details.get("altura"), altura_valida(fields.get("COMPRADOR ALTURA")),
                    altura_valida(fields.get("ALTURA DESTINATARIO")), altura_valida(fields.get("ALTURA")))
    domicilio = _first(fields.get("DOMICILIO DESTINATARIO"), fields.get("DIRECCION DESTINATARIO"),
                       fields.get("DOMICILIO"), fields.get("DIRECCION"), details.get("domicilio"))
    details["calle"], details["altura"] = direccion_etiqueta(calle, altura, domicilio)
    for key, names, pattern in (
        ("piso", ("COMPRADOR PISO", "PISO"), r"piso"),
        ("dpto", ("COMPRADOR DPTO", "DPTO", "DEPTO", "DEPARTAMENTO"), r"de?pto\.?|departamento"),
    ):
        if not details.get(key):
            suffix = re.match(
                rf"{re.escape(details['calle'])}\b.*?\s+(?:{pattern})\s*[:.]?\s+([\w°º/-]+)",
                domicilio, re.IGNORECASE,
            )
            details[key] = _first(*(fields.get(name) for name in names), suffix.group(1) if suffix else "")
    return details


def _label_buyer_columns(details: dict[str, str], row: dict) -> None:
    """La grilla de Epresis también devuelve el comprador en columnas planas."""
    columns = {
        "destinatario": ("comprador_apellido_nombre",),
        "calle": ("comprador_calle",), "altura": ("comprador_altura",),
        "piso": ("comprador_piso",), "dpto": ("comprador_dpto",),
        "provincia": ("comprador_provincia",), "localidad": ("comprador_localidad",),
        "codigo_postal": ("comprador_cp",),
        "telefono": ("comprador_celular", "comprador_telefono"),
        "email": ("comprador_email",),
        "destino_empresa": ("comprador_empresa",), "destino_nro_socio": ("nro_socio",),
        "destino_documento": ("comprador_documento", "comprador_dni"),
        "destino_cuit": ("comprador_cuit",), "destino_observaciones": ("comprador_other_info",),
        "destino_hora_desde": ("comprador_horario_desde",), "destino_hora_hasta": ("comprador_horario_hasta",),
        "envio_observaciones": ("datosenvios_observaciones", "datos_envios_observaciones"),
        **{f"destino_obs{i}": (f"comprador_obs{i}",) for i in range(1, 5)},
    }
    for key, names in columns.items():
        value = _first(*(row.get(name) for name in names))
        if value:
            details[key] = altura_valida(value) if key == "altura" else value


async def _label_buyer_form(page) -> dict[str, str]:
    """Lee los campos originales del destino, separados de la dirección de origen."""
    fields = {
        "cliente_id": "cliente_id", "remito": "rto_cliente",
        "destinatario": "apellido_nombre", "calle": "calle", "altura": "altura",
        "piso": "piso", "dpto": "dpto", "provincia": "provincia", "localidad": "localidad",
        "codigo_postal": "cp", "telefono": "celular", "email": "email",
        "destino_empresa": "empresa", "destino_tipo_doc": "tipo_doc",
        "destino_documento": "documento", "destino_cuit": "cuit", "destino_nro_socio": "nroSocio",
        "destino_autorizado": "apellido_nombre_autorizado", "destino_documento_autorizado": "documento_autorizado",
        "destino_tipo_iva": "comprador_tipo_iva", "destino_fecha_servicio": "fecha_servicio",
        "destino_hora_desde": "hora_desde", "destino_hora_hasta": "hora_hasta",
        "envio_observaciones": "datosenvios_observaciones", "destino_observaciones": "other_info",
        **{f"destino_obs{i}": f"obs{i}" for i in range(1, 5)},
    }
    return await page.evaluate("""fields => {
      const form = document.querySelector('#formulario [name="rto_cliente"]')?.form;
      if (!form) return {};
      const result = {};
      for (const [key, name] of Object.entries(fields)) {
        const value = form.elements.namedItem(name)?.value?.trim();
        if (value) result[key] = value;
      }
      if (result.cliente_id) {
        const option = form.elements.namedItem('cliente_id')?.selectedOptions?.[0];
        if (option) result.cliente = option.textContent.trim();
      }
      return result;
    }""", fields)


def _exact_registry_identity(dni_key: str, excel_dist: dict) -> bool:
    """Only an unambiguous registry row for the guide's DNI is trustworthy."""
    return bool(dni_key and excel_dist and excel_dist.get("phone")
                and excel_dist.get("dni") == dni_key and not excel_dist.get("ambiguous"))


async def _reference_rows(api, value, field, today):
    """En la grilla fecha_remito filtra el alta, fecha_ingreso_planta es depósito."""
    start = today - timedelta(days=7)
    payload = api.make_payload("", today.strftime("%d/%m/%Y"), False)
    payload.update(fecha_ingreso_planta="", limit="100")
    payload[field] = value
    agent = field == "guia_agente"
    if agent:
        payload["fecha_remito"] = f"{start:%d/%m/%Y} - {today:%d/%m/%Y}"
    candidates = {}
    seen = set()
    while True:
        payload["offset"] = str(len(seen))
        result = await api._post_pairs(api.settings["filter_path"], list(payload.items()), "buscar referencia de guía")
        rows = result["rows"]
        for row in rows:
            guide = _s(row.get("id") or row.get("retiro_id"))
            if not guide.isdigit() or guide in seen:
                raise ValueError("Epresis cambió los resultados. Volvé a buscar.")
            seen.add(guide)
            raw = (row.get("guia_agente") or row.get("guiaAgente")) if agent else (row.get("remito") or row.get("rto_cliente"))
            if _unwrap_excel(raw) != value:
                continue
            text = _guide_date(row.get("fecha_hora"), row.get("fecha_ingreso"))
            day = datetime.strptime(text, "%d/%m/%Y").date() if text else None
            if agent and (not day or not start <= day <= today):
                continue
            candidates[guide] = (day, row)
        if not result.get("has_more") and len(seen) >= int(result["total"]):
            break
        if not rows:
            raise ValueError("Epresis devolvió una búsqueda incompleta. Volvé a intentar.")
    if not candidates:
        return None
    if len(candidates)>1 and any(not day for day,_ in candidates.values()):
        raise ValueError("Hay varios envíos sin fecha verificable. Buscá por número de guía.")
    last = max(day for day,_ in candidates.values())
    latest = [row for day,row in candidates.values() if day==last]
    if len(latest)>1:
        raise ValueError("Hay varios envíos con ese código en la misma fecha. Buscá por número de guía.")
    row = latest[0]
    info = _guide_info(row, value, "Guía Agente" if agent else "Remito")
    if len(candidates)>1:
        info.message = f"Más reciente de {len(candidates)} coincidencias"
    if info.retiro_id:
        if not hasattr(api, "_guide_cache"):
            api._guide_cache = {}
        api._guide_cache[str(info.retiro_id)] = row
    return info


async def _recent_agent(api, value):
    today = api.lookup_day
    try:
        result = await _reference_rows(api, value, "guia_agente", today)
        if not result and len(value)==4:
            result = await _reference_rows(api, value, "rto_cliente", today)
    except ValueError:
        raise
    except Exception:
        raise ValueError("No pude verificar el código en Epresis. Volvé a buscar.") from None
    if result:
        return result
    return ResolvedGuide(value, resolution_status="unresolved",
        message=f"Sin coincidencia por guía o remito ni por Guía Agente del {today-timedelta(days=7):%d/%m/%Y} al {today:%d/%m/%Y}.")


async def search_shipments(cfg: dict, identifiers: list[str], logger, *, for_labels: bool = False) -> list[dict[str, str]]:
    """Búsqueda masiva no destructiva de guía/remito/Guía Agente."""
    from app.descarga.auth import ensure_authenticated, extract_csrf_token
    settings = epresis_settings(cfg)
    ce = cfg.get("cambio_estado") or {}
    bg = cfg.get("busqueda_guias") or {}
    settings["remito_search_path"] = str(ce.get("remito_search_path") or "/tracker/searchByRemitoCliente")
    settings["guia_agente_search_path"] = str(ce.get("guia_agente_search_path") or "/tracker/searchByGuiaAgente")
    settings["distributor_search_path"] = str(
        bg.get("distributor_search_path")
        or (cfg.get("denuncias") or {}).get("distributor_search_path")
        or "/distribuidores/lista-distribuidores"
    )
    settings["distributor_excel_path"] = str(
        bg.get("distributor_excel_path") or "/distribuidores/excelDistribuidores"
    )
    arrival_url = settings["base_url"].rstrip("/") + str(ce.get("arrival_path") or "/guias/arribo_paquetes")

    out: list[dict[str, str]] = []
    seen_guides: set[str] = set()
    distributor_cache: dict[tuple[str, str], list[dict]] = {}

    async with async_playwright() as p:
        profile = resolve_path(cfg, "epresis_profile")
        profile.mkdir(parents=True, exist_ok=True)
        context = await p.chromium.launch_persistent_context(**chromium_options(),
            user_data_dir=str(profile),
            headless=bool(settings.get("headless", True)),
            accept_downloads=True,
        )
        try:
            page = context.pages[0] if context.pages else await context.new_page()
            await ensure_authenticated(page, settings, logger)
            response = await page.goto(arrival_url, wait_until="domcontentloaded", timeout=settings["request_timeout_ms"])
            if response is not None and response.status >= 400:
                raise RuntimeError(f"Epresis devolvió HTTP {response.status} al abrir Arribo de Paquetes.")
            csrf = await extract_csrf_token(page)
            api = EpresisAPI(context.request, settings, csrf, logger, referer=arrival_url)

            # El padrón completo sólo se descarga si falta el teléfono en la ficha.
            # Las fichas ya leídas se reutilizan durante esta búsqueda.
            distributor_excel_index = None
            direct_distributor_cache = {}
            api.lookup_day = operation_date()

            async def lookup(value):
                value = str(value).strip()
                if len(value) == 4 and value.isdigit():
                    return await _recent_agent(api, value)
                return await _resolve_one(context, api, csrf, settings, arrival_url, value, logger,
                                          agent_lookup=_recent_agent)

            resolved_inputs = await ordered_map(identifiers, lookup)
            # Las consultas de grilla son independientes y de solo lectura.
            # Compartir el resultado por guía evita releerla cuando aparece
            # por varios identificadores, sin reutilizar una ficha equivocada.
            guides = list(dict.fromkeys(str(item.retiro_id) for item in resolved_inputs
                                        if not isinstance(item, BaseException) and getattr(item, 'retiro_id', None)))
            guide_rows = dict(zip(guides, await ordered_map(guides, lambda guide: _filter_guide(api, guide))))

            for idx, value in enumerate(identifiers, start=1):
                value = str(value).strip()
                if not value:
                    continue
                logger.info("[BUSQUEDA] Resolviendo %s/%s: %s", idx, len(identifiers), value)
                try:
                    resolved = resolved_inputs[idx - 1]
                    if isinstance(resolved, BaseException):
                        raise resolved
                    if not resolved.retiro_id:
                        out.append({"entrada": value, "error": resolved.message or "No encontrado"})
                        continue
                    guide = str(resolved.retiro_id)
                    if guide in seen_guides:
                        continue
                    seen_guides.add(guide)
                    row = guide_rows[guide]
                    if isinstance(row, BaseException):
                        raise row
                    row = row or {}
                    details = _details_from_row(row, guide, for_labels=for_labels)
                    details["entrada"] = value
                    details["tipo_detectado"] = resolved.detected_type
                    if getattr(resolved, "message", ""):
                        details["aviso_busqueda"] = resolved.message

                    if for_labels:
                        _label_buyer_columns(details, row)
                        try:
                            show_url = settings["base_url"].rstrip("/") + f"/guias/editar-guia-v2/show/{guide}"
                            await page.goto(show_url, wait_until="domcontentloaded", timeout=settings["request_timeout_ms"])
                            details.update(await _label_buyer_form(page))
                        except Exception as exc:
                            logger.warning("[ETIQUETAS] No pude leer el formulario de la guía %s: %s", guide, type(exc).__name__)
                        out.append(_label_details(details, {}))
                        continue

                    # Completar datos que el filtro no exponga usando el show ya conocido.
                    # También tomamos el enlace REAL del nombre del distribuidor; Epresis
                    # lo apunta a /distribuidores/show/<ID>.
                    distributor_ref: dict[str, str] = {}
                    try:
                        show_url = settings["base_url"].rstrip("/") + f"/guias/editar-guia-v2/show/{guide}"
                        await page.goto(show_url, wait_until="domcontentloaded", timeout=settings["request_timeout_ms"])
                        labeled = await _scrape_labeled_values(page)
                        details = _merge_show(details, labeled)
                        if details.get("foto") != "Sí" and await _photo_from_show(page, labeled):
                            details["foto"] = "Sí"
                        distributor_ref = await _extract_distributor_reference(page)
                        if distributor_ref.get("name") and not details.get("distribuidor_raw"):
                            details["distribuidor_raw"] = distributor_ref["name"]
                        details["distribuidor_id"] = distributor_ref.get("id", "")
                        details["distribuidor_url"] = distributor_ref.get("url", "")
                    except Exception as exc:
                        logger.warning("[BUSQUEDA] No pude completar show/%s: %s", guide, exc)

                    dist_raw = details.get("distribuidor_raw", "")
                    parsed_dni, parsed_name = _parse_distributor_text(dist_raw)
                    ref_dni, ref_name = _parse_distributor_text(distributor_ref.get("name", ""))
                    dni_key = parsed_dni or ref_dni or details.get("guia_distribuidor_dni", "")

                    # Fuente principal: la ficha REAL enlazada desde el nombre del distribuidor
                    # dentro del show de la guía. Así usamos el ID exacto de Epresis.
                    direct_dist: dict[str, str] = {}
                    dist_url = details.get("distribuidor_url", "")
                    if dist_url:
                        try:
                            if dist_url not in direct_distributor_cache:
                                direct_distributor_cache[dist_url] = await _scrape_distributor_show(
                                    page, dist_url, int(settings.get("request_timeout_ms", 30000))
                                )
                            direct_dist = direct_distributor_cache[dist_url]
                        except Exception as exc:
                            logger.warning("[BUSQUEDA] No pude leer ficha distribuidor %s: %s", dist_url, exc)

                    dni_key = dni_key or documento(direct_dist)
                    direct_dist = dict(direct_dist, phone=primer_valido(
                        direct_dist.get("celular"), direct_dist.get("telefono"), direct_dist.get("phone")))

                    from app.mensajes_choferes.telefonos import opciones_telefono
                    guide_name = ref_name or parsed_name or direct_dist.get('name', '')
                    dist = {'dni': dni_key, 'name': guide_name, 'phone': ''}
                    alternative_options = []
                    if direct_dist.get("phone"):
                        dist.update(direct_dist)
                        dist['name'] = direct_dist.get('name') or guide_name
                        source = 'ficha del distribuidor'
                    else:
                        cache_key = (dni_key, guide_name)
                        if cache_key not in distributor_cache:
                            matches = await _related_distributor_rows(context, settings, csrf, dni_key, guide_name, logger)
                            candidates = related_phones(dni_key, guide_name, matches)
                            if not candidates or not candidates[0]['dni_exacto']:
                                if distributor_excel_index is None:
                                    distributor_excel_index = await _download_distributor_excel_index(page, context, settings, logger)
                                records = getattr(distributor_excel_index, 'records', distributor_excel_index.values())
                                matches = [*matches, *records]
                                candidates = related_phones(dni_key, guide_name, matches)
                            if len(candidates) == 1 and candidates[0]['dni_exacto']:
                                exact = [r for r in matches if documento(r) == dni_key and
                                         primer_valido(r.get('celular'), r.get('telefono'))]
                                if len(exact) == 1:
                                    candidates[0]['options'] = opciones_telefono(
                                        exact[0].get('telefono'), exact[0].get('celular'), 'Distribuidores')
                            if not candidates and dni_key:
                                legacy = await _search_distributor(context, page, settings, csrf, dist_raw, logger)
                                candidates = related_phones(dni_key, guide_name, [legacy])
                            distributor_cache[cache_key] = candidates
                        candidates = distributor_cache[cache_key]
                        alternative_options = [{'numero': item['numero'], 'origen': item['origen']} for item in candidates]
                        source = 'búsqueda de distribuidores'
                        if len(candidates) == 1:
                            dist['phone'] = candidates[0]['numero']
                            source = candidates[0]['origen']
                            dist['options'] = candidates[0].get('options')
                        elif candidates:
                            source = 'varios perfiles: elegí un número'

                    # Usar el contacto de la guía sólo tras agotar Distribuidores.
                    # Nunca desempatar perfiles distintos con un número de la guía.
                    from_order = False
                    if not dist.get("phone") and not alternative_options and dist.get("name"):
                        mobile = details.get("distribuidor_celular")
                        landline = details.get("distribuidor_telefono")
                        number = primer_valido(mobile, landline)
                        if number:
                            dist.update(phone=number, celular=mobile, telefono=landline)
                            from_order = True

                    # Identity as assigned to the guide, independent of the
                    # phone directory lookup, for manual phone corrections.
                    details["guia_distribuidor_dni"] = dni_key
                    details["guia_distribuidor_nombre"] = distributor_ref.get("name", "") or parsed_name
                    details["distribuidor_dni"] = dist.get("dni", "") or parsed_dni
                    details["distribuidor_nombre"] = dist.get("name", "") or distributor_ref.get("name", "") or parsed_name
                    details["distribuidor_telefono"] = dist.get("phone", "")
                    details["telefono_fuente"] = "Datos del pedido" if from_order else source
                    details["distribuidor_telefonos"] = dist.get('options') or alternative_options or opciones_telefono(
                        dist.get("telefono"), dist.get("celular"), details["telefono_fuente"], dist.get("phone"))
                    # related_phones ya descartó documentos incompatibles y
                    # exige el nombre completo si no puede cotejar ambos DNI.
                    unique_profile = len(alternative_options) == 1
                    details["chofer_verificado"] = bool(
                        (direct_dist.get("phone") and distributor_ref.get("id"))
                        or unique_profile or from_order
                    )
                    if not details.get("distribuidor_id") and dni_key and (unique_profile or from_order):
                        details["distribuidor_id"] = "dni:" + dni_key
                    details["show_url"] = settings["base_url"].rstrip("/") + f"/guias/editar-guia-v2/show/{guide}"
                    out.append(details)
                except Exception as exc:
                    logger.exception("[BUSQUEDA] Error resolviendo %s", value)
                    out.append({"entrada": value, "error": str(exc)})
            return out
        finally:
            await context.close()


__all__ = ["extract_identifiers", "search_shipments"]
