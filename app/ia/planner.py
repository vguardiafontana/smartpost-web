"""El modelo sólo propone campos. Ni las claves de operación ni las guías se ejecutan aquí."""
import hashlib
import json
import re

from app.busqueda_guias.service import extract_identifiers
from app.core.runtime_paths import user_path
from app.core.utils import normalize_text as norm
from app.ia.cloud import command
from app.ia import sellers, zones, insights

ACTIONS = {"": "Instrucción incompleta",
           "denuncia":"Preparar denuncia", "sitio":"Página oficial de denuncias",
           "descargas":"Denuncias descargadas", "fotos":"Visitas sin foto",
           "reportes":"Reportes y Visitas", "ruta_sd":"Same Day en ruta",
           "distribuidor":"Buscar distribuidor", "directo":"WhatsApp al distribuidor",
           "conteo":"Contadores de Clover BI", "archive":"Archivar chats de SmartPost",
           "unarchive":"Desarchivar chats", "foto":"Transcribir foto", "buscar": "Búsqueda de guías", "estado": "Cambio de estado v2",
           "mensaje": "Mensajes a choferes", "zona": "WhatsApp al grupo de la zona", "etiquetas": "Creación de etiquetas",
           "21": "Reporte de las 21", "23": "Reporte de las 23 · FLEX", "sd": "Reporte Same Day"}
STATES = {"ruta":70, "puerta":204, "entregada":39, "primera visita":127,
          "segunda visita":119, "tercera visita":183, "reprogramacion":117, "arribado":134,
          "rechazado":51, "sin stock":203}
ALIASES = {70:r"EN RUTA|A RUTA|EN REPARTO|EN CAMINO|EN DISTRIBUCION", 204:r"EN LA PUERTA|EN PUERTA",39:r"POD|ENTREGAD[OA]S?",
           117:r"REPROGRAM(?:ACION|ADOS?|ADAS?|AR)",127:r"(?:PRIMERA|1RA|1) VISITA",
           119:r"(?:SEGUNDA|2DA|2) VISITA",183:r"(?:TERCERA|3RA|3) VISITA",
           134:r"ARRIBAD[OA]S?",51:r"RECHAZAD[OA]S?",203:r"SIN STOCK"}
REPORTS = ("21","23","sd")


_KEYS = "accion origen destino localidad seller distribuidor mensaje vista agrupar campos formato ordenar pregunta".split()
_SCHEMA = {"type":"object","required":_KEYS,"additionalProperties":False,
           "properties":{key:{"type":"string"} for key in _KEYS}}
_SCHEMA["properties"]["accion"]["enum"] = [k for k in ACTIONS if k] + ["conversar","aclarar"]
_SCHEMA["properties"]["formato"]["enum"] = ["","auto","tabla","fichas","numeros"]
_SCHEMA["properties"]["vista"]["enum"] = ["","lista","resumen","cantidad","ranking","analisis"]


def suggest(text, gemini, groq, followup=False):
    prompt = """Interpretá la intención en español rioplatense. Devolvé solo JSON con strings. Claves: """ + ",".join(_KEYS) + """.
Vacío si no se pidió. accion=buscar para ver, contar, comparar o analizar pedidos. "Pasame los envíos en ruta" pide una lista, incluso Same Day. "Pasalos a en ruta" cambia estado. conversar para charla o explicar. aclarar y pregunta breve ante ambigüedad.
Solo por orden explícita: estado (cambio), mensaje (a chofer), zona (grupo), directo (a distribuidor), distribuidor (buscar persona), etiquetas, denuncia, fotos (visitas sin foto), conteo (Clover), reportes (reportes y visitas), ruta_sd (Excel Same Day en ruta), 21,23,sd (cierres).
origen=estados actuales separados por comas, destino=nuevo estado. Usá """ + ",".join(STATES) + """.
localidad, seller, distribuidor y mensaje son literales. No confundas columna o agrupación con filtro.
vista=lista,cantidad,ranking,resumen o analisis si pide interpretar. agrupar y campos separados por comas, ordenar por una columna. Opciones: """ + ",".join(insights.FIELDS) + """.
Elegí formato tabla para comparar, fichas para detalle, numeros para copiar solo IDs, auto si no especifica. campos en orden pedido o vacío si pide lista general. Cliente final=destinatario. Comercio=seller. Nunca inventes valores."""
    if followup:
        prompt += " Repregunta sobre una lista ya consultada. Solo nuevos filtros y formato."
    masked = re.sub(r"\b\d{4,}\b","GUIA",text[:1800])
    raw, model = command(prompt+"\nConsulta: "+masked, gemini, groq, schema=_SCHEMA, effort="medium")
    obj = json.loads(raw[raw.index("{"):raw.rindex("}")+1])
    if not isinstance(obj,dict) or any(not isinstance(v,str) for v in obj.values()):
        raise ValueError("Revisá la interpretación.")
    return obj, model


def memory_file():
    return user_path("ia/correcciones.json")


def signature(text):
    canonical = re.sub(r"\b\d{5,20}\b", "GUIA", norm(text))
    return hashlib.sha256(canonical.encode()).hexdigest()


def memories():
    try:
        return json.loads(memory_file().read_text(encoding="utf8"))
    except (OSError,ValueError):
        return {}


def remember(text, fields):
    data = memories()
    data[signature(text)] = {k:fields.get(k) for k in ("action","source","target","area","city","template","service","seller")}
    path = memory_file()
    path.parent.mkdir(parents=True,exist_ok=True)
    path.with_suffix(".tmp").write_text(json.dumps(data,ensure_ascii=False),encoding="utf8")
    path.with_suffix(".tmp").replace(path)


# Solo consultas inequívocas de lectura. Cualquier filtro o intención adicional pasa al modelo.
_SIMPLE_LIST = re.compile(
    r"(?:(?:DAME|DECIME|PASAME|MOSTRAME|LISTAME|TRAEME|QUIERO VER|BUSCAME|BUSCA) )?"
    r"(?:TODOS )?(?:LOS )?(?:ENVIOS|PEDIDOS|PAQUETES) "
    r"(?:(?:DE )?(?:FLEX|SAME ?DAY) )?(?:(?:QUE )?(?:ESTAN |FIGURAN ))?"
    r"(?:EN RUTA|EN LA PUERTA|EN REPARTO|ARRIBADOS|ENTREGADOS)"
    r"(?: QUE HAYA)?(?: AHORA)?(?: (?:EN |DE )?(?:FLEX|SAME ?DAY))?(?: DE HOY| HOY)?(?: POR FAVOR)?"
)


def interpret(text, cloud=False, gemini=False, groq=True, *, followup=False):
    key = norm(text)
    ids = extract_identifiers(text)
    without_photos = re.search(r"\b(?:SIN FOTOS?|FALTAN FOTOS?|FOTOS? PENDIENTES?|SIN EVIDENCIA|NO (?:TIENEN?|TIENE|TRAEN|CARGARON|SUBIERON|HAY) (?:LA |LAS )?FOTOS?)\b",key)
    literal = re.search(r'(?i)\b(?:diciendo|avisando|que diga|con el texto|con el mensaje|mensaje:)\s+(.+)',text,re.S)
    if not literal:
        literal = re.search(r'[“"]([^"”]+)[”"]\s*$', text,re.S)
    if literal:
        ids = extract_identifiers(text[:literal.start(1)])
        key = norm(text[:literal.start(1)])
    if not followup and _SIMPLE_LIST.fullmatch(key):
        cloud=False
    remembered = memories().get(signature(text)) if not followup else None
    try:
        ai, model = suggest(text,gemini,groq,followup) if cloud else ({}, "")
        note = f"Propuesta de {model}. Revisá los datos." if cloud else "Comandos básicos. Revisá los filtros."
    except Exception as exc:
        ai = {}
        note = (str(exc) if type(exc) is ValueError else "Respuesta inválida de la IA.") + " Usé los comandos básicos."
    action = ai.get("accion","")
    if action not in ACTIONS:
        action = ""
    read = insights.read_request(key,ai,ids,without_photos)
    if followup:
        action="buscar"
    elif ai.get("accion")=="conversar" and not (insights.READ.search(key) and insights.SUBJECT.search(key)):
        action=""
    elif read or _SIMPLE_LIST.fullmatch(key):
        action="buscar"
    elif ai.get("accion")=="conversar":
        action=""
    elif ai.get("accion")=="aclarar" and ai.get("pregunta"):
        raise ValueError(ai["pregunta"][:250])
    elif "DENUNCIA" in key:
        if not ids and re.search("CARPETA|DESCARGAD|VER PDF",key):
            action="descargas"
        elif not ids and re.search("PAGINA|SITIO|WEB|PORTAL|ABRI",key):
            action="sitio"
        else:
            action="denuncia"
    elif re.search(r"\bDESARCHIVA",key):
        action="unarchive"
    elif re.search(r"\bARCHIVA",key) and re.search("CHAT|WHATS",key):
        action="archive"
    elif "VISITA" in key and without_photos:
        action="fotos"
    elif re.search("CUANT[OA]S|CONTADOR|CONTAME|CANTIDAD",key) and re.search("CLOVER|EN LA PUERTA|EN RUTA",key) and not ids:
        action="conteo"
    elif re.search(r"SAME ?DAY EN RUTA",key) and re.search(r"REPORTE|EXCEL|EXPORT|GENER|SACA|MANDA|ENVIA|HACEME",key):
        action="ruta_sd"
    elif key in ("HACEME LOS REPORTES","GENERA LOS REPORTES","PREPARA LOS REPORTES","MANDA LOS REPORTES") or re.search(r"REPORTES? (?:Y |DE )?VISITAS|REPORTES? (?:DE |POR )?SELLERS?|REPORTES (?:FINALES|DEL DIA)|TODOS LOS REPORTES",key):
        action="reportes"
    elif "DISTRIBUIDOR" in key and not re.search(r"\b(?:PEDIDO|GUIA|REMITO)S?\b",key) and (not ids or "DNI" in key):
        action="directo" if re.search("MANDA|ENVIA|ESCRIBI|AVISA|WHATS",key) else "distribuidor"
    elif re.search(r"\b(REPORTE|INFORME|CIERRE|EFECTIVIDAD)S?\b",key):
        action = ("sd" if re.search("SAME ?DAY",key) else "21" if re.search(r"\b(21|VEINTIUN[AO]?|ZONA)\b",key)
                  else "23" if re.search(r"\b(23|VEINTITRES|FLEX)\b",key) else "")
    elif re.search(r"\b(?:ZONAS?|GRUPO DE REPARTO)\b",key) and re.search(r"MENSAJE|WHATS ?APP|AVISA|ESCRIBI|NOTIFICA|MANDA|ENVIA|PEDILE",key) and not re.search(r"CHOFER|DISTRIBUIDOR",key):
        action = "zona"
    elif "ETIQUETA" in key:
        action = "etiquetas"
    elif re.search(r"MENSAJE|AVISA|ESCRIBI|NOTIFICA|MANDALE|WHATS ?APP|DECILE|PEDILE",key):
        action = "mensaje"
    elif re.search(r"CAMBIA|\bPAS(?:A|AR|ALO|ALA|ALOS|ALAS)\b|MARCA|PONE|MOVER|ACTUALIZA",key):
        action = "estado"
    elif re.search(r"BUSCA|LISTA|CONSULTA|MOSTRA",key):
        action = "buscar"
    elif action in ("archive","unarchive","sitio","descargas","foto"):
        action = ""
    elif ids and not re.search("[A-Z]",key):
        action = "buscar"
    if action in (*REPORTS,"reportes","ruta_sd") and not insights.REPORT.search(key) and not re.search(r"\b(?:HACEME|EXPORT\w*|SACA\w*|MANDA\w*|ENVIA\w*|GENERA\w*)\b.*\bSAME ?DAY\b",key):
        action=""
    if action=="estado" and re.search(r"\bPASAME\b",key) and not re.search(r"\b(?:CAMBIA\w*|MARCA\w*|PONE\w*)\b",key):
        action="buscar"
    if action=="estado" and not re.search(r"CAMBI|PAS[AEO]|MARCA|PONE|MOVER|ACTUALIZA|ASIGNA|REPROGRAMA|REGISTRA|LLEVA|MODIFICA|DEJA",key):
        action=""
    if action=="zona" and not re.search(r"\b(?:ZONAS?|GRUPO DE REPARTO)\b",key):
        action=""
    if action=="zona":
        prefix = re.split(r"\b(?:DICIENDO|AVISANDO|QUE DIGA)\b",key)[0]
        ids = extract_identifiers(prefix)
        key = prefix
    seller = sellers.from_prompt(key,ai.get("seller",""),ai.get("localidad","")) if action in ("estado","mensaje","zona","etiquetas","buscar","") else ""
    shape=insights.shape(key,ai) if action=="buscar" else {}
    if action=="buscar":
        hint=norm(ai.get("seller",""))
        if "seller" in shape.get("fields",()) and not re.search(r"\b(?:DEL SELLER|DEL CLIENTE|SELLER [A-Z]+ (?:EN RUTA|QUE))\b",key):
            seller=hint=""
        if hint in ("SELLER","CLIENTE","SAME DAY","FLEX","TODOS","SM","CADA SELLER"):
            hint=""
        if hint and " "+hint+" " in " "+key+" ":
            seller=hint
        elif (re.search(r"\b(?:POR|QUE|CADA|SEGUN EL|CUAL) (?:SELLER|CLIENTE)\b",key) or
              re.match(r"^(?:SAME ?DAY|FLEX|AYER|HOY|TODOS|LOS PEDIDOS|LOS ENVIOS|LOS PAQUETES|LAS GUIAS|ESA LISTA|ESTA LISTA|CADA|ESOS|ZONA)\b",seller)):
            seller=""
        if ai.get("accion")=="buscar" and not hint and not re.search(r"\b(?:SELLER|SELER|CELLER|CELER|DEL CLIENTE)\b",key):
            seller=""
    if not action and seller and re.search(r"PEDIDOS?|GUIAS?|ARRIBAD",key):
        action = "buscar"
    hits = sorted((m.start(),sid) for sid,pattern in ALIASES.items()
                  for m in re.finditer(r"\b(?:"+pattern+r")\b",key))
    src, dst = None, None
    if hits:
        src = hits[0][1]
        if action == "estado":
            if len(hits) == 2:
                src,dst = hits[0][1],hits[1][1]
                prefix = key[:hits[0][0]].strip()
                if prefix.endswith((" A"," COMO")) or (STATES.get(ai.get('origen')) == dst and STATES.get(ai.get('destino')) == src and not key[:hits[1][0]].strip().endswith((" A"," COMO"))):
                    src,dst = dst,src
            elif len(hits)==1 and not re.search(r"ESTA[N]? |FIGURA[N]? |QUE SON |SALIERON ",key[:hits[0][0]]):
                dst,src=src,None
    sources=tuple(dict.fromkeys(sid for _,sid in hits)) if action=="buscar" else ()
    if action=="buscar" and not sources:
        sources=tuple(dict.fromkeys(STATES[n.strip()] for n in ai.get("origen","").lower().split(",") if n.strip() in STATES))
        src=sources[0] if sources else None
    area = re.search(r"\b(?:ZONA (SUR|NORTE|OESTE|CABA)|CABA)\b",key)
    city = norm(ai.get("localidad",""))
    if not city or city not in key or city in ("SUR","NORTE","OESTE","CABA"):
        city = ""
    if city and city in seller:
        city = ""
    if "LA PLATA" in key and "LA PLATA" not in seller:
        city = "LA PLATA"
    if remembered and not _SIMPLE_LIST.fullmatch(key) and remembered.get("action")==action and action in ("buscar","estado","etiquetas"):
        seller=seller or remembered.get("seller","")
        city=city or remembered.get("city","")
    check_key = key.replace("NO ENVIAR","SIN ENVIAR")
    if action=="fotos" and without_photos:
        check_key = check_key.replace(without_photos[0],"SIN FOTO")
    if action=="buscar":
        check_key=re.sub(r"\bNO (?:REPORTES?|INFORMES?|EXCEL|ARCHIVOS?)\b","",check_key)
        check_key=check_key.replace("MENOS PEDIDOS","POCOS PEDIDOS")
    if re.search(r"\b(NO |EXCEPTO |MENOS |SALVO )",check_key) and not (action=="mensaje" and "NO RECIB" in key and not key.startswith("NO ")):
        action = ""
        note = "Hay una negación o excepción. Reescribí el pedido indicando solo lo que querés hacer."
    if "PROBLEMA" in key and "ENTREGA" in key and not ids:
        src = None
        action = ""
        note = "Problema de entrega no es un estado único. Indicá las guías o el estado preciso."
    template = ("prioridad" if "PRIORI" in key else "entregado" if "NO RECIB" in key else
                "visita_cliente_en_domicilio" if "VISITA" in key else "")
    if not seller and "seller" not in shape.get("groups",()) and "seller" not in shape.get("fields",()) and re.search(r"\b(?:SELLER|SELER|CELLER|CELER)\b",key) and action in ("estado","mensaje","zona","etiquetas","buscar"):
        action = ""
        note = "Falta el nombre del seller. Completalo antes de consultar."
    custom = literal[1].strip() if literal else ""
    quoted = ai.get("mensaje","").strip()
    if not custom and quoted and quoted in text and not template and not extract_identifiers(quoted):
        custom = quoted
    who = re.search(r"\bDISTRIBUIDOR(?:A)?\s+(?:CON )?(?:DNI )?(.+)",key)
    name = re.split(r"\b(?:POR WHATSAPP|PARA|DICIENDO|AVISANDO|CON EL|QUE DIGA|MENSAJE)\b",who[1])[0].strip() if who else ""
    if ai.get("distribuidor") and norm(ai["distribuidor"]) in key and not name:
        name=ai["distribuidor"]
    if action in ("directo","distribuidor") and not name:
        action=""
        note="Incluí el nombre o DNI del distribuidor en la instrucción."
    if action=="mensaje" and not custom and not template:
        speech = re.search(r"(?i)\b(?:decile|avisale|pedile|escribile)\b.*?\bque\s+(.+)",text,re.S)
        if speech:
            custom=speech[1].strip()
    if action=="mensaje" and custom:
        template=""
    return dict(action=action, ids=ids, source=src, target=dst, seller=seller, who=name, sources=sources, **shape,
                body=(zones.body(text) or custom) if action=="zona" else custom if action in ("mensaje","directo") else "",
                area=(area.group(1) or "CABA") if area else "", city=city.title(),
                service="SM" if re.search(r"SAME ?DAY",key) else "FLEX" if "FLEX" in key else "",
                template=template, note=note)
