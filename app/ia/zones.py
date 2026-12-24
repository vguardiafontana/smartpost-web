"""Mensajes para el grupo operativo de la zona de destino de una guía."""
from collections import defaultdict
from uuid import uuid4
import re

from app.core.config import load_config, resolve_path
from app.core.state import StateDB
from app.core.utils import normalize_text as norm
from app.delivery.gateway import esperar_turno, operacion, recordar_despacho
from app.delivery.types import Destino

AREAS = ("CABA", "NORTE", "OESTE", "SUR")


def area(row):
    value = norm(row.get("zona_destino") or row.get("zona") or "").removeprefix("ZONA ")
    first = value.split(" ")[0]
    return first if first in AREAS else ""


def body(text):
    match = re.search(r"\b(?:diciendo|avisando|que diga|mensaje:)\s+(.+)",text,re.I|re.S)
    if match and norm(match[1]) not in ("QUE SE ENTREGUE CON PRIORIDAD","QUE LO ENTREGUEN CON PRIORIDAD","CON PRIORIDAD"):
        return match[1].strip()
    if re.search(r"\b(?:PRIORIDAD|PRIORITARI[OA]S?|PRIORICEN|PRIORI[ZS]AR)\b",norm(text)):
        return "Por favor, entregar con prioridad. Gracias."
    return ""


def binding(cfg,zone):
    return (cfg.get("whatsapp",{}).get("baileys_groups") or {}).get("ia:zona:"+zone) or {}


def add_messages(plan,found):
    groups=defaultdict(list)
    for guide,row in found.items():
        zone=area(row)
        if not zone:
            plan.warnings.append(f"{guide}: Epresis no identificó la zona. No se envía.")
            continue
        groups[zone].append((guide,row))
    for zone,rows in groups.items():
        group=binding(plan.cfg,zone)
        if not all(group.get(k) for k in ("titulo","cuenta","jid")):
            plan.warnings.append(f"{zone} · {len(rows)} pedido(s) sin grupo. Abrí Grupos por zona y vinculalo.")
            continue
        lines=[]
        for guide,row in rows:
            fields=[f"Guía {guide}", row.get("cliente"), "Remito "+str(row["remito"]) if row.get("remito") else "",
                    row.get("zona_destino") or row.get("zona"),row.get("comprador_localidad")]
            lines.append(" · ".join(str(x) for x in fields if x))
        text="\n".join(lines)+"\n"+plan.options["body"]
        desc=f"{zone} → {group['titulo']} · {len(rows)} pedido(s)\n{text}"
        plan.items.append((desc,(zone,text)))


async def send(plan,items):
    cfg=load_config()
    for zone,_ in items:
        if not binding(cfg,zone) or binding(cfg,zone)!=binding(plan.cfg,zone):
            raise ValueError("Cambió el grupo de la zona. Volvé a preparar el envío.")
    state=StateDB(resolve_path(cfg,"state_db"))
    status=[]
    try:
        async with operacion(cfg,motor="baileys") as wa:
            for zone,text in items:
                group=binding(cfg,zone)
                try:
                    dest=await wa.resolver_destino(Destino("grupo",group["titulo"],"ia:zona:"+zone))
                    if dest.cuenta!=group["cuenta"] or dest.tipo!="grupo":
                        raise ValueError("Cambió la cuenta de WhatsApp.")
                    await esperar_turno(cfg,state)
                    result=await wa.enviar_texto(dest,text,id_envio=uuid4().hex,
                                                 antes_de_enviar=lambda:recordar_despacho(state))
                    if result.estado!="sent":
                        status.append(zone+" · "+(result.detalle or "Sin confirmar. Revisá el chat antes de repetir."))
                        break
                except Exception as exc:
                    status.append(f"{zone} · Lote detenido. Revisá el chat antes de repetir. {exc}")
                    break
                status.append(f"{zone} · Enviado a {group['titulo']}")
    finally:
        state.close()
    if len(status)<len(items):
        status.append(f"Grupos pendientes: {len(items)-len(status)}")
    return "\n".join(status),None
