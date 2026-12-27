"""Consultas de solo lectura y análisis en memoria de los resultados de Epresis."""
from collections import Counter
import json
from dataclasses import dataclass, field
import re
from time import monotonic

from app.cambio_estado.states import STATE_BY_ID
from app.core.utils import normalize_text as norm
from app.nocturnos.service import seller_name
from app.ia.presentation import FIELDS, format_options, render

GROUPS = ("seller","zona","localidad","servicio","chofer","estado")
STATUS = {v.split(" - ")[0]: k for k,v in STATE_BY_ID.items()}
TASK = re.compile(r"\b(?:DENUNCIA\w*|(?:DES)?ARCHIVA\w*|ETIQUETAS?|WHATS ?APP|MENSAJES?|AVISA\w*|"
                  r"ESCRIBI\w*|DECILE|PEDILE|NOTIFICA\w*|MANDALE\w*|ENVIALE\w*|CAMBIA\w*|"
                  r"MODIFICA\w*|MOVE\w*|MARCA\w*|ACTUALIZA\w*|PONE\w*|ASIGNA\w*|REPROGRAMAR|"
                  r"PAS(?:A|ALOS|ALAS|ALO|ALA|AR)|DEJA\w*)\b")
REPORT = re.compile(r"\b(?:REPORTES?|INFORMES?|EXCEL|XLSX|EXPORT\w*|CIERRE|EFECTIVIDAD)\b")
READ = re.compile(r"\b(?:DAME|DECIME|MOSTRA\w*|TRAEME|PASAME|QUIERO VER|QUIERO SABER|TENES|"
                  r"LISTA\w*|BUSCA\w*|CONSULTA\w*|NECESITO|CUALES|CUANT[OA]S|CANTIDAD|HAY|"
                  r"RESUMI\w*|AGRUPA\w*|SEPARA\w*|ORDENA\w*|ANALIZA\w*|COMPARA\w*|DESGLOSA\w*|RANKING)\b")
SUBJECT = re.compile(r"\b(?:PEDIDOS?|GUIAS?|REMITOS?|ENVIOS?|PAQUETES?|EN RUTA|EN LA PUERTA|"
                     r"EN PUERTA|ARRIBAD[OA]S?|REPROGRAMAD[OA]S?|ENTREGAD[OA]S?|EN REPARTO|"
                     r"EN CAMINO|SELLERS?|EN DISTRIBUCION)\b")


def read_request(key, ai, ids, without_photos):
    key=re.sub(r"\b(?:SIN|NO) (?:(?:HACER|GENERAR|ENVIAR|MANDAR|EXPORTAR)\w* )?(?:EL |LOS )?(?:REPORTES?|INFORMES?|EXCEL|ARCHIVOS?)\b","",key)
    if re.fullmatch(r"(?:DECIME )?CUANTOS (?:PEDIDOS |ENVIOS |PAQUETES )?(?:HAY |ESTAN )?(?:EN LA PUERTA|EN PUERTA|EN RUTA)(?: HAY)?(?: HOY)?",key):
        return False
    if (REPORT.search(key) and re.search(r"\b(?:DAME|PASAME|MOSTRA\w*|LISTA\w*|TRAEME) (?:TOD[OA]S )?(?:L[OA]S )?(?:PEDIDOS|GUIAS|REMITOS|ENVIOS|PAQUETES)\b",key)
            and not TASK.search(key) and not re.search(r"\b(?:EXPORT\w*|GENER\w*|MAND\w*|ENVIAR|EXCEL)\b",key)):
        return True
    if without_photos or TASK.search(key) or REPORT.search(key) or "CLOVER" in key:
        return False
    if re.search(r"\b(?:MANDA|ENVIA|GENERA|SACA|HACEME)\w* (?:EL )?SAME ?DAY EN RUTA\b",key):
        return False
    if re.search(r"\b(?:DISTRIBUIDOR|CHOFER)\b",key) and not SUBJECT.search(key) and not ids:
        return False
    if ai.get("accion") == "buscar":
        return True
    if SUBJECT.search(key) and (READ.search(key) or re.search(r"\b(?:EN RUTA|EN LA PUERTA|EN REPARTO|EN CAMINO)\b",key)):
        return True
    return bool(ids and (READ.search(key) or SUBJECT.search(key)))


def refinement(key):
    if TASK.search(key) or REPORT.search(key) or re.search(r"\b(?:HOY|AYER|ANTEAYER|CLOVER|VOLVE|NUEVA CONSULTA|DE NUEVO)\b",key):
        return False
    if re.match(r"^(?:Y |AHORA )?CUANTOS ",key) and not re.search(r"\b(?:SON|HAY|QUEDAN|TIENE|PEDIDOS|ENVIOS|SELLERS|CHOFERES|POR|DE ESOS)\b",key):
        return False
    return bool(re.search(r"\b(?:DE ES[OA]S|DE EST[OA]S|DE LA LISTA|DE LOS ANTERIORES|LOS MISMOS|"
                          r"AGRUPAL[OA]S|SEPARAL[OA]S|ORDENAL[OA]S|DESGLOSAL[OA]S|FILTRAL[OA]S|"
                          r"DE ELL[OA]S|PRIORIZARIAS|QUE RECOMENDAS|QUE CONCLUSIONES|QUE HARIAS|QUE OBSERVAS|ANALIZALOS|QUEDATE CON|DE ES[AE] (?:LISTA|GRUPO)|DE LA CONSULTA ANTERIOR)\b",key)
                or re.match(r"^(?:Y |AHORA )?(?:SOLO |NADA MAS |CUANTOS |POR |LOS DE |DE (?:ZONA |LA PLATA)|"
                            r"QUE (?:SELLER|ZONA|LOCALIDAD|CHOFER)|CUAL (?:TIENE|ES EL QUE)|DAME SOLO |MOSTRAME SOLO |SOLO LAS GUIAS)",key)
                and not re.search(r"\b(?:BUSCA\w*|EN RUTA|EN PUERTA|EN LA PUERTA|ARRIBADOS|ENTREGADOS)\b",key))


def shape(key, ai):
    def allowed(name, options):
        return tuple(dict.fromkeys(k.strip().lower() for k in ai.get(name,"").split(",")
                                   if k.strip().lower() in options))
    groups = allowed("agrupar", GROUPS)
    fields = allowed("campos", FIELDS)
    aliases = {"seller":r"SELLER|CLIENTE|COMERCIO","zona":"ZONA","localidad":"LOCALIDAD",
               "servicio":"SERVICIO","chofer":"CHOFER|DISTRIBUIDOR","estado":"ESTADO"}
    explicit = [name for name, alias in aliases.items()
                if re.search(r"\b(?:POR|CADA|QUE|CUAL|SEGUN|SEGUN EL) (?:"+alias+r")\b",key)]
    if explicit and not groups:
        groups=tuple(explicit)
    mode=ai.get("vista","")
    if mode not in ("lista","cantidad","resumen","ranking","analisis"):
        mode="lista"
    if re.search(r"\b(?:DAME|PASAME|TRAEME|MOSTRA\w*|LISTA\w*) (?:TOD[OA]S )?(?:L[OA]S )?(?:PEDIDOS|GUIAS|REMITOS|ENVIOS|PAQUETES)\b",key):
        mode="lista"
    if re.search(r"\b(?:RESUMEN|RESUMI\w*)\b",key):
        mode="resumen"
    if re.search(r"\b(?:CUANTOS|CUANTAS|CANTIDAD|CONTALOS|TOTAL DE)\b",key):
        mode="cantidad"
    if re.search(r"\b(?:RANKING|TOP|TIENE MAS|TIENE MENOS|MAYOR CANTIDAD|CON MAS PEDIDOS)\b",key):
        mode="ranking"
    if re.search(r"\b(?:SOLO|UNICAMENTE|NADA MAS) (?:LOS |LAS )?(?:NUMEROS DE )?(GUIAS?|REMITOS?|NUMEROS?)\b",key):
        fields=("remito",) if "REMITO" in key else ("guia",)
        mode="lista"
    if not fields and "TELEFONO" in key and re.search("CHOFER|DISTRIBUIDOR",key):
        fields=("guia","chofer","telefono")
    if "DIRECCION" in key and not fields:
        fields=("guia","direccion","localidad")
    if re.search(r"\b(?:ANALIZA\w*|RECOMENDA\w*|CONCLUSIONES|SUGERI\w*|QUE HARIAS|QUE OBSERVAS|PRIORIZARIAS|CONVIENE PRIORIZAR)\b",key):
        mode="analisis"
    top = re.search(r"\b(?:TOP|PRIMEROS|PRIMERAS|MOSTRAME LOS|DAME LOS) (\d{1,3})\b",key)
    return dict(**format_options(key, ai, fields, groups), view=mode, limit=int(top[1]) if top else 0,
                ascending=bool(re.search("MENOS PEDIDOS|TIENE MENOS|MENOR A MAYOR",key)))


def description(o):
    parts=[]
    if o.get("view")=="analisis":
        parts.append("Analizar cantidades y comparar la distribución de pedidos")
    if o.get("view") in ("cantidad", "ranking", "resumen"):
        parts.append({"cantidad":"Contar pedidos","ranking":"Ordenar por cantidad","resumen":"Resumir pedidos"}[o["view"]])
    if o.get("groups"):
        parts.append("Agrupar por "+", ".join(FIELDS[k].lower() for k in o["groups"]))
    if o.get("fields") and o.get("view")=="lista":
        parts.append("Mostrar "+", ".join(FIELDS[k].lower() for k in o["fields"]))
    if o.get('order'):
        parts.append('Ordenar por '+FIELDS[o['order']].lower())
    if o.get("limit"):
        parts.append(f"Mostrar hasta {o['limit']} resultados")
    return "\n".join(parts)


@dataclass
class Snapshot:
    rows: list
    created: float
    label: str
    presentation: dict = field(default_factory=dict)

    def fresh(self):
        return monotonic()-self.created < 900


def snapshot(found, details, options):
    rows=[]
    for guide,r in found.items():
        d=details.get(guide,{})
        def first(*values):
            return next((str(v).strip() for v in values if isinstance(v,(int,str)) and str(v).strip()),"")
        sid=STATUS.get(r.get("codigo_estado"))
        rows.append(dict(guia=guide,remito=first(r.get("remito"),d.get("remito")),
            seller=seller_name(r) or first(d.get("cliente")),
            estado=STATE_BY_ID[sid].split(" - ",1)[-1] if sid else first(r.get("estado"),r.get("codigo_estado")),
            estado_id=sid, zona=first(r.get("zona_destino"),r.get("zona"),d.get("zona")),
            localidad=first(r.get("comprador_localidad"),d.get("localidad")),
            servicio=first(r.get("servicio_codigo"),d.get("servicio")),
            direccion=first(r.get("domicilio"),d.get("domicilio")),
            chofer=first(d.get("distribuidor_nombre"),r.get("distribuidor_nombre"),r.get("distribuidor")),
            telefono=first(d.get("distribuidor_telefono"),r.get("distribuidor_telefono")),
            destinatario=first(d.get("destinatario"),r.get("comprador_apellido_nombre")),
            ingreso=first(d.get("fecha_ingreso"),r.get("fecha_ingreso_planta"))[:10],
            agente=first(d.get("guia_agente"),r.get("guia_agente"))))
    label="Guías consultadas" if options["ids"] else f"Ingreso del {options['day']:%d/%m/%Y}"
    return Snapshot(rows,monotonic(),label)


def filter_snapshot(snap,o):
    rows=snap.rows
    if o.get("ids"):
        rows=[r for r in rows if set(o["ids"]).intersection((r["guia"],r["remito"],r["agente"]))]
    for opt,col in (("area","zona"),("city","localidad"),("seller","seller"),("service","servicio")):
        if o.get(opt):
            target=norm(o[opt])
            rows=[r for r in rows if (" "+target+" ") in (" "+norm(r[col])+" ")]
    if o.get("sources"):
        rows=[r for r in rows if r["estado_id"] in o["sources"]]
    return Snapshot(rows,snap.created,snap.label)


def analyze(snap, options, question, groq, gemini):
    """Solo totales por categoría. Los nombres se sustituyen en la PC."""
    table=render(snap,options)
    if not snap.rows or options.get("view")!="analisis":
        return table
    if not (groq or gemini):
        return table+"\n\nPara interpretar los resultados, activá Groq o Gemini en Ajustes."
    from app.ia import cloud
    aliases={}
    totals={}
    keys=tuple(dict.fromkeys((*options.get("groups",()),"estado","servicio","zona","seller","localidad","chofer")))
    for key in keys:
        counts=Counter(row[key] or "" for row in snap.rows)
        if not any(counts):
            continue
        items={}
        for number,(name,count) in enumerate(counts.most_common(12),1):
            code=f"{key.upper()}_{number}"
            if not name:
                code="SIN_DATO"
            elif key=="estado" and name in {s.split(" - ",1)[-1] for s in STATE_BY_ID.values()}:
                code=name
            elif key=="servicio" and name in {"FLEX","SM","24-48"}:
                code=name
            else:
                aliases[code]=name
            items[code]=count
        if len(counts)>12:
            items["OTROS"]=len(snap.rows)-sum(items.values())
        totals[key]=items
    prompt=("Respondé la consulta como analista logístico de SmartPost, en español rioplatense. "
            "Usá únicamente los conteos reales adjuntos. Cada dimensión describe el mismo conjunto, "
            "no sumes dimensiones ni deduzcas cruces, causas, urgencias ni demoras sin evidencia. "
            "Si falta un dato decilo. Conservá cada identificador de categoría exactamente como está. "
            "Diferenciá observaciones y recomendaciones en hasta 120 palabras. No ejecutes tareas ni digas que las hiciste.\n"
            "Consulta: "+re.sub(r"\b\d{4,}\b","GUIA",question[:1800])+
            "\nDatos: "+json.dumps(dict(pedidos=len(snap.rows),totales=totals),ensure_ascii=False))
    try:
        reply,_=cloud.command(prompt,gemini,groq,effort='high')
        reply=re.sub(r"\b[A-Z]+_\d+\b",lambda m: aliases.get(m[0],m[0]),reply)
        return reply+"\n\n"+table
    except (ValueError, KeyError, IndexError, OSError):
        return table+"\n\nNo pude completar la interpretación con la IA. Estos son los conteos de la consulta."
