from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from datetime import date, timedelta
from string import Formatter

from app.core.utils import normalize_text

ADDRESS = "domicilio"
RETURNS = "devoluciones"
ISSUES = {48: "Dirección incorrecta", 97: "Cancelado", 51: "Rechazado por destinatario", 119: "Segunda visita"}
RETURNED = {135: "En proceso de devolución", 136: "Devuelto"}
RETURN_STATES = {97, 51, 119, *RETURNED}
CODES = {"DI": 48, "CA": 97, "R": 51, "2DAV": 119, "135": 135, "136": 136}
NAMES = {normalize_text(name): key for key, name in {**ISSUES, **RETURNED}.items()}
NAMES.update({"DOMICILIO INCORRECTO": 48, "2 VISITA": 119, "2DA VISITA": 119, "2A VISITA": 119})
DEFAULTS = {
    ADDRESS: ("¡Hola! Te escribimos de SmartPost por la guía {guia}. Nos informaron que la dirección de entrega "
              "es incorrecta. ¿Nos podés confirmar la dirección correcta con calle, altura, localidad y, "
              "si corresponde, piso y departamento? ¡Gracias!"),
    RETURNS: ("¡Hola! Te escribimos de SmartPost. Mañana, {fecha_devolucion}, tenés que devolver "
              "estos paquetes en la oficina, no al jefe de mesa.\n\n{pedidos}\n\n¡Gracias!"),
}
FIELDS = {ADDRESS: ("guia", "remito", "nombre", "seller", "direccion", "estado"),
          RETURNS: ("pedidos", "fecha_devolucion", "nombre", "estado", "guia", "remito", "seller", "direccion")}


class IncidentError(Exception):
    pass


def state_id(name="", code=""):
    return CODES.get(str(code).strip().upper()) or NAMES.get(normalize_text(name), 0)


@dataclass
class Incident:
    day: str
    guide: str
    issue: int
    receipt: str = ""
    customer: str = ""
    address: str = ""
    driver: str = ""
    seller: str = ""
    current: int = 0
    status: str = ""
    phone: str = ""
    identity: str = ""
    qr: str = ""
    note: str = ""
    delivery: str = ""
    sent_at: str = ""
    present: bool = True
    verified: bool = False
    prior_notice: str = ""

    @property
    def module(self):
        return ADDRESS if self.issue == 48 else RETURNS

    @property
    def key(self):
        return self.module, self.day, self.guide

    @property
    def name(self):
        return self.customer if self.module == ADDRESS else self.driver

    @property
    def notified(self):
        return self.delivery == "sent" or self.prior_notice == "sent"

    @property
    def available(self):
        return (not self.prior_notice and self.verified and self.present and self.issue == self.current and bool(self.phone)
                and self.delivery in ("", "not_sent") and not self.note)

    @property
    def result(self):
        if self.delivery == "sent":
            return "Enviado"
        if self.prior_notice:
            return "Ya avisado otro día" if self.prior_notice == "sent" else "Aviso anterior sin confirmar"
        if self.delivery in ("sending", "unconfirmed"):
            return "Sin confirmar · revisá el chat"
        if self.note:
            return self.note
        if not self.present:
            return "Fuera de incidencias"
        if not self.verified:
            return "Sin verificar"
        if self.current in RETURNED:
            return "Ya en devolución" if self.current == 135 else "Ya devuelto"
        if self.current != self.issue:
            return "Cambió el estado"
        if self.delivery == "not_sent":
            return "No enviado"
        if self.phone:
            return "Listo"
        return "Sin teléfono" if self.module == ADDRESS else "Sin contacto verificado"

    @property
    def pending(self):
        return self.notified and self.verified and self.current in (97, 51, 119)


def return_rows(rows):
    """Una guía por período. Mantener el motivo del aviso y el estado más reciente."""
    by_guide = {}
    for row in sorted(rows, key=lambda item: item.day, reverse=True):
        if row.module != RETURNS:
            continue
        latest = by_guide.setdefault(row.guide, row)
        if latest.delivery != "sent" and row.delivery == "sent":
            by_guide[row.guide] = replace(row, current=latest.current, status=latest.status,
                                          verified=latest.verified)
    return [r for r in by_guide.values() if r.verified and r.current in RETURN_STATES]


def management_stage(row):
    if not row.notified:
        return "not_managed"
    if not row.verified:
        return "unverified"
    return {135: "started", 136: "closed"}.get(row.current, "pending")


def return_groups(rows):
    """Cada cifra y su detalle salen de la misma lista de guías."""
    groups = defaultdict(list)
    for row in return_rows(rows):
        stage = management_stage(row)
        for code in (row.issue, None):
            groups[code, "total"].append(row)
            groups[code, stage].append(row)
            if stage in ("pending", "started"):
                groups[code, "waiting"].append(row)
            if row.notified:
                groups[code, "sent"].append(row)
    return groups


def totals(rows):
    if rows and rows[0].module == RETURNS:
        rows = return_rows(rows)
    counts = Counter(r.issue for r in rows)
    counts.update(r.current for r in rows if r.verified and r.current in RETURNED)
    counts["total"] = len(rows)
    counts["sent"] = sum(r.notified for r in rows)
    counts.update(management_stage(r) for r in rows)
    counts["waiting"] = counts["pending"] + counts["started"]
    counts["unknown"] = sum(not r.verified for r in rows)
    counts["no_phone"] = sum(not r.phone and r.verified and r.current == r.issue for r in rows)
    counts["contacts"] = len({r.phone for r in rows if r.delivery == "sent"})
    return counts


def return_summary(rows, start, end):
    """Cierre por fecha de incidencia, independiente de los filtros de la tabla."""
    rows = return_rows(rows)
    data = totals(rows)
    period = start.strftime("%d/%m/%Y")
    if start != end:
        period += f" al {end:%d/%m/%Y}"
    lines = [
        f"Devoluciones · {period}",
        f"Paquetes con incidencia: {data['total']}",
        f"Cancelados: {data[97]} · Rechazados: {data[51]} · Segunda visita: {data[119]}",
        "",
        f"Gestionados con aviso al distribuidor: {data['sent']}",
        f"Por devolver: {data['waiting']} ({data['pending']} sin iniciar y {data['started']} en proceso)",
        f"Devueltos de los gestionados: {data['closed']}",
    ]
    lines += [
        "",
        f"Sin aviso confirmado: {data['not_managed']}",
        f"Total devueltos en Epresis, con o sin aviso: {data[136]}",
    ]
    return "\n".join(lines)


def variables(module, text):
    if not text.strip() or len(text) > 3000:
        raise IncidentError("Escribí un mensaje de hasta 3.000 caracteres.")
    keys = set()
    try:
        for _, key, fmt, conversion in Formatter().parse(text):
            if key is not None:
                if key not in FIELDS[module] or fmt or conversion:
                    raise ValueError
                keys.add(key)
    except ValueError:
        raise IncidentError("Revisá las llaves y usá las variables que aparecen debajo del mensaje.") from None
    return keys


def return_detail(row):
    return (f"• Guía {row.guide} · {ISSUES[row.issue]}\n"
            f"  Seller: {row.seller}\n  Dirección: {row.address}")


def render(text, rows):
    row = rows[0]
    values = dict(guia=row.guide, remito=row.receipt, nombre=row.name, seller=row.seller,
                  direccion=row.address, estado=ISSUES[row.issue],
                  fecha_devolucion=(date.fromisoformat(row.day) + timedelta(days=1)).strftime("%d/%m"),
                  pedidos="\n\n".join(return_detail(r) for r in rows) if row.module == RETURNS else "")
    keys = variables(row.module, text)
    if any(not values[key] for key in keys):
        raise IncidentError("Falta un dato del mensaje")
    result = text.format_map(values).strip()
    if row.module == RETURNS and "pedidos" not in keys:
        if len(rows) == 1:
            labels = {"guia": "Guía", "estado": "Estado", "seller": "Seller", "direccion": "Dirección"}
            extra = "\n".join(f"{label}: {values[k]}" for k, label in labels.items() if k not in keys)
        else:
            extra = values["pedidos"]
        if extra:
            result += "\n\n" + extra
    return result


def batches(module, rows, text):
    keys = variables(module, text)
    grouped = defaultdict(list)
    identities, numbers = defaultdict(set), defaultdict(set)
    for row in rows:
        if row.module != module or not row.available:
            continue
        if module == RETURNS:
            if not row.seller or not row.address:
                row.note = "Falta seller o dirección. Revisá la guía en Epresis."
                continue
            identities[row.phone].add(row.identity)
            numbers[row.identity].add(row.phone)
        single = module == ADDRESS or keys.intersection({"guia", "remito", "seller", "direccion"})
        group = (row.day, row.phone, row.identity, row.guide if single else "",
                 row.issue if "estado" in keys else 0)
        grouped[group].append(row)
    for group in grouped.values():
        first = group[0]
        if module == RETURNS and (not first.identity or len(identities[first.phone]) > 1
                                  or len(numbers[first.identity]) > 1):
            for item in group:
                item.note = "Revisá el perfil y el teléfono"
            continue
        for pos in range(0, len(group), 40):
            chunk = group[pos:pos + 40]
            try:
                yield chunk, render(text, chunk)
            except IncidentError as error:
                for item in chunk:
                    item.note = str(error)
