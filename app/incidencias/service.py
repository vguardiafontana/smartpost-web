"""Una consulta manual puede enviar. Las actualizaciones de seguimiento nunca despachan."""
import time
import uuid
from contextlib import closing
from dataclasses import dataclass

from app.core.config import load_config, resolve_path, save_config
from app.core.dates import operation_date
from app.delivery.baileys_engine import WhatsAppError
from app.delivery.gateway import esperar_turno, operacion, recordar_despacho
from app.delivery.types import Destino
from app.descarga.session import report_session

from .epresis import LOG, refresh, guide_rows, update_status, driver_key, buyer_form_phone
from .history import History
from .team import Team, saved_pin


def team_configured():
    return bool(saved_pin())
from .model import DEFAULTS, RETURNS, IncidentError, batches, render, variables


@dataclass
class Panel:
    rows: list
    images: dict
    info: str


def template(module):
    return load_config().get("incidencias", {}).get(module, DEFAULTS[module])


def save_template(module, text):
    variables(module, text)
    cfg = load_config()
    if cfg.setdefault("incidencias", {}).get(module) != text:
        cfg["incidencias"][module] = text
        save_config(cfg)


def history(cfg):
    return History(resolve_path(cfg, "state_db"))


async def recheck(api, rows, page=None):
    """Volver a verificar la asignación justo antes del despacho, sin usar la caché del lote."""
    cache = getattr(api, "_guide_cache", None)
    if isinstance(cache, dict):
        for row in rows:
            cache.pop(row.guide, None)
    raw = await guide_rows(api, [r.guide for r in rows], lambda _: None)
    ready = []
    for row in rows:
        old_phone, old_customer = row.phone, row.customer
        data = raw[row.guide]
        update_status(row, data)
        if not row.verified or row.current != row.issue:
            continue
        if row.module == RETURNS:
            key = driver_key(row, data)
            if not key or (key[0] and row.identity != key[0]):
                row.note = "Cambió el distribuidor. Volvé a buscar."
                continue
        else:
            if not row.phone and page is not None:
                row.phone = await buyer_form_phone(page, api, row.guide)
            if row.phone != old_phone or row.customer != old_customer:
                row.note = "Cambió el destinatario. Volvé a buscar."
                continue
        if row.available:
            ready.append(row)
    return ready


async def dispatch(cfg, db, wa, api, module, candidates, text, progress, stopped, page=None, team=None):
    count = 0
    for index, (group, _) in enumerate(candidates, 1):
        if stopped():
            return f"Detenido. Se confirmaron {count} avisos."
        progress(f"Enviando por Baileys · {index} de {len(candidates)}")
        await esperar_turno(cfg, db)
        try:
            target = await wa.resolver_destino(Destino("telefono", group[0].phone))
        except WhatsAppError as error:
            if error.code != "CONTACT_NOT_FOUND":
                raise
            for item in group:
                item.note = "Sin WhatsApp para ese número"
            db.save(group)
            continue
        ready = await recheck(api, group, page)
        db.save(group)
        if not ready:
            continue
        if stopped():
            return f"Detenido. Se confirmaron {count} avisos."
        if any(r.day != operation_date().isoformat() or r.module != module for r in ready):
            raise IncidentError("Cambió la fecha. Volvé a consultar las incidencias de hoy.")
        message = render(text, ready)
        attempt = uuid.uuid4().hex
        marked = False

        def reserve():
            nonlocal marked
            if team:
                today = operation_date()
                team.sync(db, module, today, today, reserve=dict(
                    attempt=attempt, guides=[r.guide for r in ready], message=message, phone=ready[0].phone))
            db.reserve(ready, attempt, message, time.time())
            marked = True
            recordar_despacho(db)

        try:
            result = await wa.enviar_texto(target, message, id_envio=attempt, antes_de_enviar=reserve)
        except Exception:
            if marked:
                db.finish(attempt, "unconfirmed", None)
                raise IncidentError("Envío sin confirmar. Revisá el chat antes de continuar.") from None
            raise
        if not marked:
            raise IncidentError("El envío no se inició. Revisá la conexión de Baileys.")
        status = result.estado if result.estado in ("sent", "not_sent") else "unconfirmed"
        db.finish(attempt, status, result.referencia)
        if team:
            team.sync(db, module, operation_date(), operation_date())
        if status != "sent":
            raise IncidentError(result.detalle or "Se interrumpió el lote. Revisá WhatsApp.")
        count += 1
    return f"Mensajes confirmados por Baileys: {count}. Revisá el detalle por guía."


async def run(module, start, end, progress, stopped, *, message=None, tracking_only=False, pin=None, sync_only=False):
    today = operation_date()
    if start > end or end > today:
        raise IncidentError("Elegí un rango válido que termine como máximo hoy.")
    if message is not None:
        if tracking_only or start != today or end != today:
            raise IncidentError("Sólo se pueden enviar incidencias de hoy.")
        variables(module, message)
    cfg = load_config()
    with closing(history(cfg)) as db:
        team = Team(pin)
        team.sync(db, module, start, end)
        if pin:
            from .model import ADDRESS
            team.sync(db, ADDRESS if module == RETURNS else RETURNS, start, end)
            team.remember()
        if sync_only:
            return Panel(db.read(module, start, end), {}, "Historial sincronizado con el equipo.")
        async with report_session(cfg, LOG, False) as browser:
            rows, images = await refresh(browser, db, module, start, end, progress,
                                         tracking_only=tracking_only)
            team.sync(db, module, start, end)
            rows = db.read(module, start, end)
            info = "Consulta sincronizada con el equipo. No se enviaron mensajes."
            if message is not None:
                candidates = list(batches(module, rows, message))
                db.save(rows)
                if not candidates:
                    info = "No hay avisos nuevos para enviar. Revisá el detalle por guía."
                elif stopped():
                    info = "Detenido antes del envío."
                else:
                    try:
                        async with operacion(cfg, motor="baileys") as wa:
                            info = await dispatch(cfg, db, wa, await browser.guides(), module,
                                                  candidates, message, progress, stopped, browser.page, team)
                    except (WhatsAppError, IncidentError) as error:
                        info = f"Lote detenido. {error}"
                    except Exception:
                        info = "Lote interrumpido. Revisá el detalle y la conexión de WhatsApp."
                rows = db.read(module, start, end)
            return Panel(rows, images, info)
