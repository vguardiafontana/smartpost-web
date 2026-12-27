"""Lecturas previas y ejecución de lotes cerrados por el operador."""
from dataclasses import dataclass, field
from datetime import timedelta
import json
import logging
from time import monotonic

from app.busqueda_guias.service import search_shipments
from app.cambio_estado.service import _filter_guide
from app.cambio_estado.states import STATE_BY_ID
from app.cambio_estado_v2.service import change_states_v2
from app.core.config import load_config, resolve_path
from app.core.dates import operation_date
from app.core.output_folders import new_export_batch
from app.core.runtime_paths import data_root
from app.core.state import StateDB
from app.core.utils import normalize_text as norm
from app.descarga.session import report_session
from app.etiquetas.preparacion import direccion_etiqueta, altura_valida
from app.etiquetas.service import crear_etiquetas
from app.ia.planner import ACTIONS, REPORTS
from app.ia import sellers, zones, insights
from app.mensajes_choferes.service import initial_templates, prepare, send_batch
from app.nocturnos.reports import produce, group_name, caption
from app.nocturnos.service import clover

LOG = logging.getLogger("SmartPost.IA")


@dataclass
class Preview:
    cfg: dict = field(repr=False)
    options: dict
    items: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    created: float = field(default_factory=monotonic)
    used: bool = False
    suggestions: list = field(default_factory=list)
    snapshot: insights.Snapshot | None = field(default=None, repr=False)


def matches(row, opts):
    zone = norm(row.get("zona_destino") or row.get("zona") or "").removeprefix("ZONA ")
    states = opts.get("sources") or ([opts["source"]] if opts["source"] else [])
    return (not opts.get("seller_id") or str(row.get("cliente_id"))==opts["seller_id"]) and (not opts["area"] or zone.split(" ")[0] == opts["area"]) and (
        not opts["city"] or norm(row.get("comprador_localidad") or "") == norm(opts["city"])) and (
        not opts["service"] or row.get("servicio_codigo") == opts["service"]) and (
        not states or insights.STATUS.get(row.get("codigo_estado")) in states)


async def by_date(api, opts):
    day = opts["day"].strftime("%d/%m/%Y")
    pairs = (api.make_visits_payload(day, list(opts.get("sources") or [opts["source"]]), False) if opts["source"]
             else list(api.make_payload("", day, False).items()))
    found, seen = {}, set()
    while True:
        params = {"limit":"100", "offset":str(len(seen))}
        if opts.get("seller_id"):
            params["cliente_id"] = opts["seller_id"]
        data = await api._post_pairs(api.settings["filter_path"],
                                     [(k,params.get(k,v)) for k,v in pairs], "buscar pedidos de IA")
        for row in data["rows"]:
            guide = str(row.get("id"))
            if guide in seen or not guide.isdigit() or str(row.get("fecha_ingreso_planta"))[:10] != day:
                raise ValueError("La lista cambió o la fecha no coincide. Volvé a consultar.")
            seen.add(guide)
            if matches(row, opts):
                found[guide] = row
        if not data.get("has_more") and len(seen) >= int(data["total"]):
            return found
        if not data["rows"]:
            raise ValueError("Epresis devolvió una lista incompleta. Volvé a consultar.")


def describe(row):
    return " · ".join(str(row[k]) for k in ("cliente","estado","servicio_codigo","domicilio",
        "comprador_localidad","zona_destino") if row.get(k))


async def shipments(plan):
    cfg, o = plan.cfg, plan.options
    explicit = bool(o["ids"])
    details = {}
    if explicit:
        rows = await search_shipments(cfg, o["ids"], LOG, for_labels=o["action"]=="etiquetas")
        for row in rows:
            if row.get("error") or not row.get("guia"):
                plan.warnings.append(f"{row.get('entrada')}: {row.get('error') or 'Sin guía'}")
            else:
                details[str(row["guia"])] = row
        if not details:
            return {}, {}
    async with report_session(cfg, LOG, False) as browser:
        api = await browser.guides()
        if o.get("seller") and not await sellers.resolve(api,plan):
            return {}, {}
        if not explicit:
            found = await by_date(api, o)
        else:
            found = {}
            for guide in details:
                row = await _filter_guide(api, guide)
                if not row or str(row.get("id")) != guide or not matches(row, o):
                    plan.warnings.append(f"{guide}: no coincide con los filtros.")
                    continue
                found[guide] = row
    if not explicit and found and o["action"] in ("mensaje","etiquetas"):
        rows = await search_shipments(cfg, list(found), LOG, for_labels=o["action"]=="etiquetas")
        details = {str(r["guia"]):r for r in rows if r.get("guia") and not r.get("error")}
        for guide in found.keys() - details.keys():
            plan.warnings.append(f"{guide}: faltan datos de la ficha.")
    return found, {g:details[g] for g in found if g in details}


async def preview(o):
    action = o["action"]
    if not action or action not in ACTIONS:
        raise ValueError("Elegí una función.")
    cfg = load_config()
    plan = Preview(cfg, o.copy())
    if action in REPORTS:
        day = o["day"]
        hour = 21 if action == "21" else 23
        service = "ecommerce" if action == "sd" else "flex"
        group = group_name(cfg,hour)
        if o["send"] and not group:
            raise ValueError(f"Completá el grupo de las {hour} en Configuración.")
        if hour == 21:
            if day != operation_date():
                raise ValueError("El control de las 21 se hace con la fecha actual.")
            door, _ = await clover(day, day+timedelta(days=1),service)
            if door:
                raise ValueError(f"Clover muestra {door} en la puerta. Todavía no se puede exportar.")
        desc = ("Efectividad por zona del panel diurno · 0 en la puerta" if hour == 21
                else "Estados por cliente y capturas de pedidos en ruta por zona")
        desc += f"\nClover BI · {'FLEX' if service=='flex' else 'Same Day'} · {day:%d/%m/%Y} al {day+timedelta(days=1):%d/%m/%Y}"
        desc += f"\nEnviar por WhatsApp a {group}\n{caption(cfg,hour,service)}" if o["send"] else "\nSolo exportar · sin enviar"
        plan.options["caption"] = caption(cfg,hour,service)
        plan.items.append((desc,(hour,service)))
        return plan
    if not any(o.get(k) for k in ("ids","city","area","source","seller")) and not (action=="buscar" and (o.get("service") or o.get("all_today"))):
        raise ValueError("Indicá guías, seller, localidad, zona o estado actual para acotar la búsqueda.")
    if action == "estado" and (o["target"] not in STATE_BY_ID or o["source"] == o["target"]):
        raise ValueError("Indicá un estado nuevo distinto del actual.")
    if action == "mensaje":
        template = next((t for t in initial_templates(cfg) if t["id"]==o["template"]),None)
        if not o["template"] and o["body"]:
            text = o["body"].replace("{","{{").replace("}","}}")
            template = {"individual":text, "agrupado":text}
        if not template:
            raise ValueError("Incluí el nombre de tu plantilla o el mensaje entre comillas.")
    if action == "zona" and not o.get("body","").strip():
        raise ValueError("Escribí el mensaje para el grupo de la zona.")
    found, details = await shipments(plan)
    if action == "buscar":
        plan.snapshot = insights.snapshot(found, details, o)
    if action == "zona":
        zones.add_messages(plan,found)
    elif action == "mensaje":
        drafts, problems = prepare(list(details.values()), template)
        plan.warnings.extend(f"{g}: {msg}" for g,msg in problems)
        for draft in drafts:
            plan.items.append((f"{draft['chofer']} · {draft['telefono']} · Guías {', '.join(map(str,draft['guias']))}\n{draft['texto']}",draft))
    elif action == "etiquetas":
        seen = set()
        for g,r in details.items():
            r["calle"],r["altura"] = direccion_etiqueta(r.get("calle"), r.get("altura"), r.get("domicilio"))
            required = ("remito","cliente","calle","destinatario","provincia","localidad","codigo_postal")
            if any(not r.get(k) for k in required) or (r["altura"] and not altura_valida(r["altura"])):
                plan.warnings.append(f"{g}: completá los datos en Creación de etiquetas.")
                continue
            if r["remito"] in seen:
                raise ValueError("Hay guías con el mismo remito. Revisalas en Creación de etiquetas.")
            seen.add(r["remito"])
            r["cantidad"] = o["qty"]
            plan.items.append((f"{g} · {r['cliente']} · {r['destinatario']} · {r['calle']} {r['altura']} · {r['localidad']} {r['codigo_postal']}\nCrear o recuperar {r['cantidad']} etiqueta(s) FLEX desde {r['remito']}-01",r))
    else:
        for g,r in found.items():
            label = f"{g} · {r.get('remito') or 'Sin remito'} · {describe(r)}"
            if action == "buscar" and g in details:
                row=details[g]
                label+="\n"+" · ".join(str(row[k]) for k in ("destinatario","distribuidor_nombre","distribuidor_telefono","fecha_ingreso","fecha_ultimo_estado") if row.get(k))
            if action == "estado":
                if (not r.get("codigo_estado") or not r.get("servicio_codigo") or
                    str(r.get("fecha_ingreso_planta"))[:10] != o["day"].strftime("%d/%m/%Y")):
                    plan.warnings.append(f"{g}: verificá fecha de ingreso, servicio y estado.")
                    continue
                label += " → " + STATE_BY_ID[o["target"]]
            plan.items.append((label,r))
    plan.created = monotonic()
    return plan


async def execute(plan, indexes):
    if plan.used or not indexes or monotonic()-plan.created > 300:
        raise ValueError("Volvé a preparar la operación y revisá la selección.")
    plan.used = True
    items = [plan.items[i][1] for i in sorted(set(indexes))]
    cfg, o = plan.cfg, plan.options
    action, day = o["action"],o["day"]
    if action=="zona":
        return await zones.send(plan,items)
    if action in REPORTS:
        hour, service = items[0]
        current = load_config()
        if o["send"] and (group_name(cfg,hour) != group_name(current,hour) or
                          o["caption"] != caption(current,hour,service)):
            raise ValueError("Cambió el grupo o mensaje. Volvé a preparar el reporte.")
        path, status = await produce(cfg,hour,day,day+timedelta(days=1),service,{},send=o["send"])
        return f"{status}\n{path}",path.parent
    if action=="estado":
        expected = {str(r["id"]):(str(r.get("remito") or "").strip(),r["servicio_codigo"],r["codigo_estado"]) for r in items}
        result = await change_states_v2(cfg,[{"state_id":o["target"],"identifiers":list(expected)}],
                                        LOG,selected_date=day,night_receipts=expected)
        return "\n".join(f"{r.get('guia') or r.get('entrada')}: {r.get('change_message') or r.get('change_status')}" for r in result),None
    if action in ("mensaje","directo"):
        state = StateDB(resolve_path(cfg,"state_db"))
        statuses = ["Pendiente"]*len(items)
        def progress(i,r):
            statuses[i] = "Enviado" if r["status"]=="sent" else r.get("reason") or "Revisá el chat antes de repetir."
        try:
            await send_batch(cfg,items,"",state,progress)
        finally:
            state.close()
        return "\n".join(d["chofer"]+" · "+s for d,s in zip(items,statuses)),None
    if action=="etiquetas":
        folder = new_export_batch(data_root()/"output"/"etiquetas","Etiquetas")
        saved = {}
        def record(item):
            saved[item["remito"]] = item
            temp = folder/"etiquetas.tmp"
            temp.write_text(json.dumps(list(saved.values()),ensure_ascii=False),encoding="utf8")
            temp.replace(folder/"etiquetas.json")
        try:
            await crear_etiquetas(cfg,items,folder,on_created=record,on_result=record,reutilizar=True)
            status = "Etiquetas disponibles"
        except Exception as exc:
            status = f"Lote detenido. Revisá las guías antes de repetir. {exc}"
        return status+"\n"+str(folder)+"\n"+"\n".join(r["url"] for r in saved.values()),folder
    raise ValueError("Esta consulta no requiere ejecución.")
