"""De una instrucción a una operación revisable. Nunca se ejecuta código del modelo."""
from datetime import timedelta
import re
from time import monotonic
from uuid import uuid4

from app.core.config import load_config, report_seller_configs
from app.core.dates import operation_date
from app.core.utils import normalize_text as norm
from app.ia import actions, cloud, planner, insights
from app.ia.local import read_photo
from app.reportes.desktop_sellers import apply_desktop_sellers
from app.reportes.filter_reports import desktop_options, report_run_config
from app.mensajes_choferes.distribuidores import buscar_distribuidores
from app.mensajes_choferes.service import initial_templates, normalize_phone

NATIVE = {"denuncia","descargas","sitio","reportes","ruta_sd"}
REPORTS = {*planner.REPORTS,"reportes","ruta_sd"}


def date_for(text):
    today = operation_date()
    if re.search(r"\bANTEAYER\b",norm(text)):
        return today-timedelta(days=2)
    if re.search(r"\bAYER\b",norm(text)):
        return today-timedelta(days=1)
    matches = re.findall(r"(?<![\d/])(\d{1,2})/(\d{1,2})(?:/(\d{4}))?(?![\d/])",text)
    if len(matches)>1:
        raise ValueError("Indicá una sola fecha de ingreso por consulta.")
    if matches:
        d,m,y=matches[0]
        try:
            return today.replace(day=int(d),month=int(m),year=int(y or today.year))
        except ValueError:
            raise ValueError("Revisá la fecha. Usá día/mes/año.") from None
    if re.search(r"\b(?:MANANA|SEMANA PASADA|MES PASADO)\b",norm(text)):
        raise ValueError("Escribí la fecha exacta como día/mes/año.")
    return today


class NotATask(ValueError):
    """El pedido no corresponde a una operación de SmartPost."""


def options(text,groq,gemini):
    if re.search(r"\b(?:NO|NUNCA)\s+(?:HAGAS|MANDES|ENVIES|CAMBIES|ARCHIVES|DESARCHIVES|GENERES|EJECUTES)\b",norm(text)):
        raise ValueError("No ejecuté nada. Escribí únicamente la tarea que sí querés hacer.")
    if len(text)>1800:
        raise ValueError("La instrucción es demasiado larga. Dividila en tandas más chicas.")
    o=planner.interpret(text,groq or gemini,gemini,groq=groq)
    a=o["action"]
    if not a:
        note=o.get("note","")
        if note.startswith(("Hay una negación","Problema de entrega","Incluí","Falta el nombre")):
            raise ValueError(note)
        raise NotATask("No pude identificar una tarea única. Probá «Prepará la denuncia de la guía 1234567».")
    key=norm(text)
    o["day"]=date_for(text)
    if a=="buscar":
        o["all_today"]=bool(re.search(r"\b(?:HOY|AYER|ANTEAYER|TODOS LOS PEDIDOS|TODAS LAS GUIAS)\b",key) or (o.get("groups") and insights.SUBJECT.search(key)))
    o["qty"]=1
    o["send"]=bool(re.search(r"\b(?:ENVIA\w*|MANDA\w*|WHATS ?APP)\b",key)) and not re.search(
        r"\b(?:SIN (?:ENVIAR|MANDAR)|NO ENVIAR|SOLO EXPORT\w*|PRUEBA)\b",key)
    if a=="etiquetas":
        if re.search(r"\b\d{4,} ETIQUETAS?\b",key):
            raise ValueError("Pedí entre 1 y 100 etiquetas por guía.")
        match=re.search(r"\b(\d{1,3}|UNA|DOS|TRES|CUATRO|CINCO|SEIS|SIETE|OCHO|NUEVE|DIEZ) ETIQUETAS?\b",key)
        if match:
            value=match[1]
            o["qty"]=int(value) if value.isnumeric() else "UNA DOS TRES CUATRO CINCO SEIS SIETE OCHO NUEVE DIEZ".split().index(value)+1
        if not 1<=o["qty"]<=100:
            raise ValueError("Pedí entre 1 y 100 etiquetas por guía.")
    if a=="estado" and not o["target"]:
        raise ValueError("Indicá el estado nuevo. Por ejemplo, «Pasá a primera visita los pedidos en ruta de La Plata».")
    if a=="mensaje":
        if not o.get("body"):
            names=[t for t in initial_templates(load_config()) if " "+norm(t["nombre"])+" " in " "+key+" "]
            if names:
                o["template"]=max(names,key=lambda t:len(t["nombre"]))["id"]
        if not o.get("template") and not o.get("body"):
            raise ValueError("Agregá el texto entre comillas o indicá la plantilla, por ejemplo «entrega prioritaria».")
    if a in ("zona","directo") and not o.get("body"):
        raise ValueError("Incluí el mensaje entre comillas o después de «diciendo».")
    if a in {"zona","mensaje","directo"} and re.search(r"\b(?:NO (?:MANDE|ENVIE)|SIN ENVIAR|SOLO BORRADOR|BORRADOR|PREPARA\w* EL MENSAJE|REDACTA\w*)",key):
        o["draft"]=True
    if a=="denuncia":
        if not o["ids"]:
            raise ValueError("Incluí los números de los pedidos que querés denunciar.")
        if any(len(i)<5 for i in o["ids"]):
            raise ValueError("Para Denuncias usá la guía completa. Los códigos de 4 dígitos se consultan en Búsqueda de guías.")
        o["open_site"]=bool(re.search(r"\b(?:ABRI\w*|ENTRA\w*)\b.*\b(?:SITIO|PAGINA|WEB|PORTAL)\b",key))
        o["messages"]=bool(re.search("MENSAJE|TEXTO PARA",key))
    if a in {"reportes","ruta_sd"} and re.search(r"\b(?:SOLO (?:EL )?SELLER|DEL SELLER|EXCEPTO|UNICAMENTE EL)\b",key):
        raise ValueError("El lote usa los sellers configurados. Para uno solo, pedime buscar sus guías.")
    return o


def report_summary(cfg,o):
    same=o["action"]=="ruta_sd"
    config=report_run_config(apply_desktop_sellers(cfg),same)
    reports=desktop_options(config)
    items=[(s["seller"],s.get("whatsapp_group")) for s in report_seller_configs(config,o["day"])]
    if reports["visitas"] or reports["sameday"]:
        items.append(("Same Day en ruta" if same else "Visitas",config.get("visitas",{}).get("whatsapp_group")))
    items.extend((x["name"],x.get("group")) for x in reports.get("custom",[]) if x.get("enabled",True))
    if not items:
        raise ValueError("No hay reportes configurados para ese día.")
    if o["send"] and any(not group for _,group in items):
        raise ValueError("Faltan grupos para este lote. Revisá Administrar sellers.")
    mode="Generar y enviar por WhatsApp" if o["send"] else "Generar archivos sin enviar"
    return mode+"\n"+"\n".join(name+(" → "+group if o["send"] else "") for name,group in items)


async def prepare(text, groq=False, gemini=False, photo=None, share=False):
    if photo:
        if text and not re.search(r"LE[EAI]|TRANSCRI|COPIA|EXTRA[EÍ]|QUE DICE|OCR|NUMEROS",norm(text)):
            raise ValueError("Para usar una foto, pedime transcribirla. Después podés usar los datos revisados en otra instrucción.")
        mode="Lectura local y envío de la foto a Groq para transcribirla." if share else "Lectura local de la foto y sus códigos."
        return actions.Preview({},{"action":"foto","photo":photo,"share":share},[(mode,None)])
    o=options(text,groq,gemini)
    a=o["action"]
    plan=actions.Preview(load_config(),o)
    if a=="buscar":
        if not any(o.get(k) for k in ("ids","city","area","source","seller","service","all_today")):
            raise ValueError("Incluí un pedido, seller, zona, localidad o estado en la instrucción.")
        if o["seller"]:
            async with actions.report_session(plan.cfg,actions.LOG,False) as browser:
                api=await browser.guides()
                if not await actions.sellers.resolve(api,plan):
                    if len(plan.suggestions)!=1:
                        raise ValueError("Hay varios sellers parecidos. Escribí el nombre exacto.\n"+"\n".join(n for _,n in plan.suggestions))
                    o["choice"]=plan.suggestions[0]
                    plan.warnings.append(f"Interpreté «{o['seller']}» como «{o['choice'][1]}».")
                    o["seller"]=o["choice"][1]
                else:
                    o["choice"]=(o["seller_id"],o["seller"])
        filters=[", ".join(o["ids"]),o["seller"],o["area"],o["city"],o["service"],*(actions.STATE_BY_ID[sid] for sid in o["sources"])]
        desc=" · ".join(["Consultar Epresis",*(v for v in filters if v)])
        if not o["ids"]:
            desc+=f"\nFecha de ingreso · {o['day']:%d/%m/%Y}"
        if detail:=insights.description(o):
            desc+="\n"+detail
        if o.get("view")=="analisis":
            o["question"],o["groq"],o["gemini"]=text,groq,gemini
            if groq or gemini:
                desc+="\nLa IA recibirá conteos agrupados, sin nombres ni datos de las guías."
        desc+="\nSolo lectura. Sin archivos, envíos ni cambios de estado."
    elif a in ("reportes","ruta_sd"):
        desc=report_summary(plan.cfg,o)
    elif a=="denuncia":
        desc="Buscar en Epresis los pedidos "+", ".join(o["ids"])+".\nPreparar datos del chofer, domicilios y mensajes por seller en Denuncias."
        if o["open_site"]:
            desc+="\nAbrir la página oficial."
        desc+="\nNo se presenta la denuncia ni se envían mensajes."
    elif a=="descargas":
        desc="Abrir la carpeta de denuncias descargadas en el Explorador."
    elif a=="sitio":
        desc="Abrir la página oficial de denuncias en el navegador."
    elif a=="fotos":
        desc="Revisar las visitas de la fecha y listar las guías con fotos pendientes."
    elif a=="conteo":
        o["clover_service"]={"SM":"ecommerce","FLEX":"flex","":"flex,ecommerce,ecommerce2448"}[o["service"]]
        desc="Consultar en Clover BI cuántos pedidos están en la puerta y en ruta · "+(o["service"] or "Todos los servicios")
    elif a in ("archive","unarchive"):
        desc=("Desarchivar todos los chats archivados." if a=="unarchive" else "Archivar los chats de la lista Smart Post.")+" Se usará WhatsApp Web."
    elif a=="distribuidor":
        desc="Buscar en el padrón de Epresis y mostrar los teléfonos de "+o["who"]+"."
    elif a=="directo":
        rows=await buscar_distribuidores(plan.cfg,o["who"])
        if len(rows)!=1:
            raise ValueError("No encontré un único distribuidor. Incluí su DNI o su nombre completo.")
        row=rows[0]
        numbers={normalize_phone(t["numero"]) for t in row.get("phone_options") or [] if t.get("numero")}
        if row.get("phone"):
            numbers.add(normalize_phone(row["phone"]))
        if len(numbers)!=1:
            raise ValueError("No hay un único número verificable. Revisá la ficha del distribuidor.")
        phone=numbers.pop()
        draft=dict(id=uuid4().hex,chofer=row["name"],telefono=phone,guias=[],texto=o["body"],filas=[])
        plan.items.append((f"{row['name']} · {phone}\n{o['body']}",draft))
        return plan
    else:
        plan=await actions.preview(o)
        if plan.suggestions:
            # Una propuesta única se muestra antes de confirmar. Nunca se elige entre homónimos.
            if len(plan.suggestions)!=1:
                raise ValueError("Hay varios sellers parecidos. Escribí el nombre exacto en la instrucción.\n"+
                                 "\n".join(name for _,name in plan.suggestions))
            o["choice"]=plan.suggestions[0]
            plan=await actions.preview(o)
            plan.warnings.insert(0,f"Interpreté «{o['seller']}» como «{o['choice'][1]}».")
        if not plan.items:
            raise ValueError("\n".join(plan.warnings) or "No encontré pedidos con esos filtros. Revisá el nombre y la fecha.")
        return plan
    plan.items.append((desc,None))
    return plan


def summary(plan):
    o=plan.options
    a=o["action"]
    lines=[planner.ACTIONS[a]]
    if a in ("estado","etiquetas","mensaje","zona","directo"):
        mode={"buscar":"Mostrar resultados","estado":"Actualizar pedidos en Epresis","etiquetas":"Crear o recuperar etiquetas FLEX",
              "mensaje":"Enviar por WhatsApp","zona":"Enviar por WhatsApp","directo":"Enviar por WhatsApp"}[a]
        if o.get("draft"):
            mode="Preparar borrador sin enviar"
        if a=="etiquetas":
            mode+=f" · {o['qty']} por pedido"
        lines.append(f"{mode} · {len(plan.items)} resultado(s)")
        if o.get("seller"):
            lines.append("Seller · "+o["seller"])
    if a in ("fotos","reportes","ruta_sd","conteo","estado","denuncia") or (a in ("etiquetas","zona","mensaje") and not o["ids"]):
        lines.append(f"Fecha · {o['day']:%d/%m/%Y}")
    if plan.warnings:
        lines.extend(["\nAvisos",*plan.warnings])
    lines.extend("\n"+label for label,_ in plan.items)
    return "\n".join(lines)


def claim(plan):
    if plan.used or monotonic()-plan.created>300:
        raise ValueError("La propuesta venció. Volvé a presionar Enter.")
    plan.used=True


async def execute(plan):
    o=plan.options
    a=o["action"]
    if a in NATIVE:
        raise ValueError("Esta tarea se ejecuta desde SmartPost Desktop.")
    if a not in ("foto","fotos","buscar","conteo","distribuidor","archive","unarchive") and not o.get("draft"):
        return await actions.execute(plan,range(len(plan.items)))
    claim(plan)
    if a=="buscar":
        found=await actions.preview(o)
        if found.snapshot is not None:
            plan.snapshot=found.snapshot
            result=insights.analyze(found.snapshot,o,o.get("question",""),o.get("groq"),o.get("gemini"))
            return "\n".join([result,*found.warnings]),None
        result="\n\n".join([*(label for label,_ in found.items),*found.warnings])
        return f"{len(found.items)} pedido(s)\n"+(result or "Sin coincidencias para esos filtros."),None
    if a=="foto":
        text=read_photo(o["photo"])
        if o["share"]:
            try:
                text="Groq · verificá los datos\n"+cloud.photo(o["photo"])+"\n\n"+text
            except Exception:
                text="No pude usar Groq. Lectura local\n"+text
        return text,None
    if a=="fotos":
        from app.visitas.fotos import search_visit_photos
        result=await search_visit_photos(plan.cfg,actions.LOG,date=o["day"].isoformat())
        rows=[r for r in result["rows"] if r["foto"]=="No"]
        return "\n".join([f"{len(rows)} con fotos pendientes · {result['unverified']} sin verificar",
            *(f"{r['guia']} · {r.get('cliente','')} · {r.get('fotos_resumen','')} fotos · {r.get('distribuidor_nombre','')}" for r in rows)]),None
    if a=="conteo":
        door,route=await actions.clover(o["day"],o["day"]+timedelta(days=1),o["clover_service"])
        return f"En la puerta · {door}\nEn ruta · {route}",None
    if a=="distribuidor":
        rows=await buscar_distribuidores(plan.cfg,o["who"])
        return "\n".join(f"{r['name']} · {r.get('dni','')} · {r.get('phone') or 'Sin número único'}" for r in rows) or "No encontré distribuidores.",None
    if a in ("archive","unarchive"):
        from app.delivery.gateway import operacion
        async with operacion(plan.cfg) as wa:
            result=await wa.archivar_desarchivar(modo=a,logger=actions.LOG,permitir_playwright=True)
        return f"Chats procesados · {result['count']}",None
    return "\n\n".join([*(label for label,_ in plan.items),*plan.warnings]),None
