"""La selección y los datos quedan en la PC. El modelo sugiere cómo presentarlos."""
from collections import Counter, defaultdict
import re

from app.core.utils import normalize_text as norm

FIELDS = {"guia":"Guía", "remito":"Remito", "seller":"Seller", "estado":"Estado",
          "zona":"Zona", "localidad":"Localidad", "servicio":"Servicio", "chofer":"Chofer",
          "direccion":"Dirección", "destinatario":"Destinatario", "telefono":"Tel. del chofer",
          "ingreso":"Ingreso", "agente":"Guía agente"}
COMPACT = ("guia","seller","destinatario","direccion","localidad")
DETAIL = ("guia","remito","agente","seller","destinatario","direccion","localidad",
          "zona","chofer","telefono","servicio","estado","ingreso")
NAMES = {
    "agente":r"GUIAS? AGENTE", "guia":r"GUIAS?|NUMEROS?(?: DE (?:GUIA|PEDIDO))?",
    "seller":r"SELLERS?|COMERCIOS?|VENDEDOR(?:ES)?", "direccion":r"DIRECCION(?:ES)?|DOMICILIOS?",
    "destinatario":r"DESTINATARI[OA]S?|CLIENTES?(?: FINALES?)?", "remito":r"REMITOS?",
    "telefono":r"TELEFONOS?|CELULARES?", "chofer":r"CHOFER(?:ES)?|DISTRIBUIDOR(?:ES)?",
    "zona":r"ZONAS?", "localidad":r"LOCALIDAD(?:ES)?", "estado":r"ESTADOS?",
    "servicio":r"SERVICIOS?", "ingreso":r"FECHAS? DE INGRESO"}
_COLUMN=re.compile(r"\b(?:"+"|".join(f"(?P<{k}>{v})" for k,v in NAMES.items())+r")\b")
REFORMAT=re.compile(r"\b(?:TABLA|COLUMNAS?|FICHAS?|DETALLA\w*|DETALLES?|TODOS LOS DATOS|"
                    r"MAS CORTO|MAS SIMPLE|MAS COMPACTO|MAS LINDO|MEJOR FORMATO|COMPLETO\w*|CON LOS DATOS|"
                    r"AGREGA\w*|SUMA\w*|INCLUI\w*|ORDENA\w*|COMO ANTES|MISMO FORMATO|"
                    r"UNO POR (?:LINEA|RENGLON)|PROLIJO|MAS ORDENADO)\b")


def requested(key):
    return tuple(dict.fromkeys(m.lastgroup for m in _COLUMN.finditer(key)))


def format_options(key, ai, fields, groups):
    layout=ai.get("formato","")
    if layout not in ("numeros","fichas","tabla"):
        layout="auto"
    full=bool(re.search(r"\b(?:TOD[OA]S? LOS (?:DATOS|CAMPOS|DETALLES)|TODA LA (?:INFO|INFORMACION)|"
                        r"DETALLAD[OA]S?|FICHAS?|DETALLE COMPLETO|DETALLE DE CADA|CON DETALLE|CON TODO|DATOS COMPLETOS)\b",key))
    if full:
        layout,fields="fichas",()
    if re.search(r"\b(?:TABLA|COLUMNAS?|CUADRO)\b",key):
        layout="tabla"
    if re.search(r"\b(?:MAS CORTO|MAS SIMPLE|MAS COMPACTO|BREVE)\b",key):
        layout,fields="tabla",("guia","seller","localidad")
    ordering=ai.get("ordenar","")
    if ordering not in FIELDS:
        ordering=""
    sort=re.search(r"\b(?:ORDENA\w*|ACOMODA\w*) (?:ALFABETICAMENTE )?(?:POR |SEGUN )(?:EL |LA )?",key)
    if sort:
        by=requested(key[sort.end():])
        if by:
            ordering=by[0]
            if not re.search("AGRUP|SEPARA",key):
                groups=()
    # Solo interpretar nombres de columnas, nunca la ciudad o el nombre del seller como tales.
    rest=re.sub(r"\b(?:ORDENA\w* |AGRUPA\w* )?POR (?:EL |LA )?(?:SELLER|ZONA|LOCALIDAD|SERVICIO|CHOFER|ESTADO|GUIA)\b","",key)
    explicit=requested(rest)
    if not full and len(explicit)>1 and re.search(r"\b(?:CON|SOLO|MOSTRA\w*|INCLUI\w*|DAME|COLUMNAS?)\b",rest):
        if not re.search(r"\b(?:DE ZONA|ZONA (?:SUR|NORTE|OESTE)|DEL SELLER|DEL CLIENTE|GUIA \d+|DE LA GUIA)\b",rest):
            fields=explicit
            layout="tabla" if len(fields)<=5 else "fichas"
    if layout=="fichas" and not explicit:
        fields=()
    if layout=="numeros" and not fields:
        fields=("remito",) if "REMITO" in key else ("guia",)
    if len(fields)>1 and layout=="numeros":
        layout="tabla"
    separator=", " if "COMA" in key else " " if "ESPACIO" in key else "\n"
    return dict(layout=layout, fields=fields, groups=groups, order=ordering,
                reverse=bool(re.search("DESCENDENTE|MAYOR A MENOR",key)),separator=separator)


def continue_format(key, opts, previous):
    """Las correcciones de formato se aplican a la última selección visible."""
    prior=previous.get("fields") or COMPACT
    if re.search(r"\b(?:AGREGA\w*|SUMA\w*|INCLUI\w*|TAMBIEN|FALTA\w*|ANADI\w*)\b",key):
        opts["fields"]=tuple(dict.fromkeys((*prior,*requested(key))))
        opts["layout"]="auto"
    elif re.search(r"\b(?:SACA\w*|QUITA\w*|SIN|OCULTA\w*) (?:LA |EL |LOS |LAS )?",key) and requested(key):
        opts["fields"]=tuple(k for k in prior if k not in requested(key))
        opts["layout"]="auto"
    elif "MISMO FORMATO" in key or (opts.get("order") and not opts.get("fields")):
        opts.update(fields=prior,layout=previous.get("layout","auto"))
    elif opts.get("layout")=="tabla" and not opts.get("fields"):
        opts["fields"]=prior if 2<=len(prior)<=5 else COMPACT
    return opts


def clean(value):
    return " ".join(str(value or "").split()) or "—"


def heading(rows,label):
    count=len(rows)
    state={r.get("estado_id") for r in rows}
    service={r.get("servicio") for r in rows}
    status={70:"en ruta",204:"en la puerta",134:"en estado Arribado",39:"con entrega registrada",
            117:"con reprogramación",127:"con primera visita"}.get(next(iter(state)),"") if len(state)==1 else ""
    kind={"FLEX":"FLEX","SM":"Same Day","24-48":"24-48"}.get(next(iter(service)),"") if len(service)==1 else ""
    title=f"Encontré {count} {'pedido' if count==1 else 'pedidos'}"
    if kind:
        title+=" "+kind
    if status:
        title+=" "+status
    if label.startswith("Ingreso del "):
        title+=" con ingreso el "+label.removeprefix("Ingreso del ")
    return title+"."


def default_fields(rows,layout):
    fields=list(DETAIL if layout=="fichas" else COMPACT)
    if layout!="fichas":
        for k in ("estado","servicio"):
            if len({r.get(k) for r in rows})>1 or (k=="estado" and rows[0].get("estado_id") not in {70,204,134,39,117,127}):
                fields.append(k)
    return tuple(k for k in fields if any(r.get(k) for r in rows))


def render(snap,o):
    rows=snap.rows
    if not rows:
        return "No encontré pedidos con esos filtros."
    groups=o.get("groups",())
    view=o.get("view","lista")
    if view in ("resumen","analisis") and not groups:
        groups=("estado","servicio")
    layout=o.get("layout","auto")
    explicit=o.get("fields",())
    if layout=="auto" and len(rows)==1 and not explicit and view=="lista":
        layout="fichas"
    fields=explicit or default_fields(rows,layout)
    limit=o.get("limit") or None
    order=o.get("order")
    if order in FIELDS:
        rows=sorted(rows,key=lambda r:norm(r.get(order) or ""),reverse=o.get("reverse",False))
    buckets=defaultdict(list)
    for row in rows:
        buckets[tuple(clean(row.get(k)) for k in groups)].append(row)
    items=sorted(buckets.items(),key=lambda pair:(len(pair[1]) if o.get("ascending") else -len(pair[1]),pair[0]))
    shown=[r for _,part in items[:limit] for r in part[:None if groups else limit]]
    # El primero, el último y los índices de una repregunta siguen el orden mostrado.
    if view=="lista":
        snap.rows=shown
        snap.presentation={"fields":fields,"layout":layout}
    if view=="lista" and len(fields)==1 and not groups:
        return o.get("separator","\n").join(clean(r.get(fields[0])) for r in shown)
    result=[heading(rows,snap.label)]
    if limit and len(items if groups else rows)>limit:
        result.append(f"Te muestro los primeros {limit}"+(" grupos." if groups else " pedidos."))
    if groups:
        result.append("Por "+" y ".join(FIELDS[k].lower() for k in groups))
        if view=="ranking" and len(items)>1 and len(items[0][1])!=len(items[1][1]):
            first,n=" / ".join(items[0][0]),len(items[0][1])
            qualifier="menos" if o.get("ascending") else "más"
            result[0]=f"{first} es el grupo con {qualifier} pedidos ({n} de {len(rows)})."
    elif order in FIELDS:
        result.append("Orden por "+FIELDS[order].lower()+".")
    if view!="lista" and not groups:
        return " ".join(result)
    if view=="lista" and not groups and not explicit and len(rows)>1 and layout!="fichas":
        counts=Counter(clean(r.get("zona")) for r in rows)
        if len(counts)<=5 and "—" not in counts:
            result.append("   ·   ".join(f"{place} ({count})" for place,count in counts.most_common()))
    for values,group in items[:limit]:
        if values:
            result.append("\n"+" / ".join(values)+f" · {len(group)} ({len(group)/len(rows):.1%})")
        if view!="lista":
            continue
        part=group[:None if groups else limit]
        if layout=="fichas" or len(fields)>5:
            for row in part:
                result.append("")
                for k in fields:
                    if explicit or row.get(k):
                        result.append(f"{FIELDS[k]}  ·  {clean(row.get(k))}")
        else:
            result.extend(["","\t".join(FIELDS[k] for k in fields)])
            result.extend("\t".join(clean(row.get(k)) for k in fields) for row in part)
    return "\n".join(result)
