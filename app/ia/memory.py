"""Referencias de conversación. Solo se leen los resultados guardados en RAM."""
import re
from dataclasses import replace

from app.ia import insights, presentation

_DIGITS = re.compile(
    r"\b(EMPIE[ZC]\w*|COMIEN[ZC]\w*|ARRAN\w*|INICI\w*|PREFIJO|TERMIN\w*|ACAB\w*|FINALIZ\w*|SUFIJO|CONT[I]?EN\w*)"
    r"\s+(?:(?:CON|EN|POR|EL|LOS|NUMERO|DIGITOS|UN) )*(\d+)\b")
_FIRST = re.compile(r"\b(?:PRIMERA (?:LISTA|CONSULTA|BUSQUEDA)|LISTA (?:ORIGINAL|INICIAL|COMPLETA)|"
                    r"CONSULTA (?:ORIGINAL|INICIAL)|TODOS LOS DEL PRINCIPIO|LOS DEL PRINCIPIO|ANTES DE FILTRAR)\b")
_PREV = re.compile(r"\b(?:LISTA|SELECCION|RESPUESTA|CONSULTA|BUSQUEDA) ANTERIOR\b")
_POSITION = re.compile(r"\b(?:EL|LA|DEL|AL|PEDIDO|GUIA) (PRIMER[OA]?|SEGUND[OA]|TERCER[OA]?|CUART[OA]|"
                       r"QUINT[OA]|SEXT[OA]|SEPTIM[OA]|OCTAV[OA]|NOVEN[OA]|DECIM[OA]|ULTIM[OA]|PENULTIM[OA])\b")
_COLUMNS = {
    "agente":r"GUIAS? AGENTE", "remito":r"REMITOS?", "telefono":r"TELEFONOS?|CELULARES?",
    "chofer":r"CHOFER(?:ES)?|DISTRIBUIDOR(?:ES)?", "destinatario":r"DESTINATARI[OA]S?",
    "seller":r"SELLERS?|COMERCIOS?", "direccion":r"DIRECCION(?:ES)?|DOMICILIOS?",
    "localidad":r"LOCALIDAD(?:ES)?", "zona":r"ZONAS?", "servicio":r"SERVICIOS?", "estado":r"ESTADOS?",
    "ingreso":r"FECHAS? DE INGRESO", "guia":r"GUIAS?(?! AGENTE)"
}
_NEW = re.compile(r"\b(?:VOLVE A (?:BUSCAR|CONSULTAR)|ACTUALIZA\w*|BUSCA\w*|NUEVA CONSULTA|EN EPRESIS|"
                  r"EN CLOVER|CONSULTA DE NUEVO|HOY|AYER|ANTEAYER|EN ESTE MOMENTO)\b")


def digits(key):
    return _DIGITS.search(key)


def matches(value, condition):
    if not condition:
        return True
    op, part = condition.groups()
    if op.startswith(("TERMIN","ACAB","FINALIZ","SUFIJO")):
        return value.endswith(part)
    if op.startswith("CONT"):
        return part in value
    return value.startswith(part)


def choose(key, current, selections):
    if not selections:
        return current
    if _FIRST.search(key):
        if "PRIMERA" in key or "PRINCIPIO" in key:
            return selections[0]
        return next((s for s in selections if s.created==current.created),current) if current else selections[0]
    if re.match(r"^(?:NO |PERDON |MEJOR )+",key) and digits(key) and current:
        return next((s for s in selections if s.created==current.created),current)
    if _PREV.search(key):
        for s in reversed(selections):
            if current is None or s.created!=current.created:
                return s
        return current or selections[-1]
    return current


def reference(key, snap):
    if not snap:
        return False
    if re.search(r"\b(?:PONELOS|PONEMELOS|PONELO|PONEME|PASALOS|PASALO|DEJAMELOS)\b.*\b(?:TABLA|FICHAS?|COLUMNAS?|COMAS?|RENGLON|LINEA|FORMATO)\b",key) and not re.search(r"\b(?:CAMBIA\w*|ENVIA\w*|MANDA\w*|WHATSAPP|ESTADO A)\b",key):
        return True
    if insights.TASK.search(key) or insights.REPORT.search(key):
        return False
    if _FIRST.search(key) or _PREV.search(key):
        return True
    if _NEW.search(key):
        return False
    if re.search(r"\b(?:NUMEROS?|GUIAS?|REMITOS?|PEDIDOS?) (?:DE GUIA )?ANTERIORES\b",key):
        return True
    if re.search(r"\b(?:SEPARA\w*|PONELOS|DAMELOS|PASAMELOS|ESCRIBILOS|LISTALOS)\b.*\b(?:COMAS?|ESPACIOS?|RENGLON|LINEA)\b",key):
        return True
    if presentation.REFORMAT.search(key) and not re.search(r"\b(?:EN RUTA|EN LA PUERTA|ARRIBADOS|CREA\w*|EXPLICA\w*|QUE ES|COMO HAGO)\b",key):
        return True
    if re.search(r"\b(?:QUITA\w*|SACA\w*|OCULTA\w*|SIN|AHORA|SOLO|MOSTRA\w*)\b",key) and presentation.requested(key) and not re.search(r"\b(?:EN RUTA|ARRIBADOS|EN PUERTA|EN LA PUERTA)\b",key):
        return True
    if len(presentation.requested(key))>=2 and not re.search(r"\b(?:EN RUTA|EN PUERTA|EN LA PUERTA|ARRIBADOS|EN REPARTO|ENTREGADOS|COMO|EXPLICA\w*)\b",key):
        return True
    if digits(key) or _POSITION.search(key):
        return True
    if re.search(r"\b(?:ME DISTE|ME PASASTE|ME MOSTRASTE|MENCIONASTE|LOS DE ANTES|DE AHI|"
                 r"DE LOS QUE|DE LAS QUE|DE ES[OA]S|DE EST[OA]S|ES[OA]S PEDIDOS|ESA LISTA|ESAS GUIAS|"
                 r"LOS ANTERIORES|ESOS MISMOS|ESA RESPUESTA|LO ANTERIOR|DE LOS \d+)\b",key):
        return True
    if re.search(r"\b(?:CUAL|QUIEN|DONDE|QUE|DECIME|DAME|MOSTRA\w*)\b",key):
        ids=set(re.findall(r"\b\d{4,}\b",key))
        if ids and any(ids.intersection((r["guia"],r["remito"],r["agente"])) for r in snap.rows):
            return True
    clean=re.sub(r"^(?:(?:NO|BUENO|MEJOR|PERDON|ENTONCES|POR FAVOR|AHORA|DALE|Y) )+","",key)
    if re.search(r"\b(?:DAME|PASAME|MOSTRA\w*|QUIERO|SOLO|UNICAMENTE|DECIME|EXTRAE\w*) (?:SOLO |UNICAMENTE )?"
                 r"(?:(?:LOS|LAS|SUS) )?(?:NUMEROS|REMITOS|GUIAS|DIRECCIONES|CHOFERES|TELEFONOS)"
                 r"(?: DE GUIA| DE PEDIDO| NADA MAS| POR FAVOR| SEPARADOS POR COMAS)?$",clean):
        return True
    return insights.refinement(clean)


def positioned(snap,key):
    pos=_POSITION.search(key)
    if not pos or _FIRST.search(key):
        return snap
    index=next(i for i,prefix in enumerate(("PRIMER","SEGUND","TERCER","CUART","QUINT","SEXT","SEPTIM","OCTAV","NOVEN","DECIM","ULTIM","PENULTIM"))
               if pos[1].startswith(prefix))
    if index>=10:
        index=len(snap.rows)-(index-9)
    return replace(snap,rows=[snap.rows[index]] if 0<=index<len(snap.rows) else [])


def projection(key, condition):
    """Distinguir la columna que se pide de los demás números de la fila."""
    if re.search(r"\b(?:POR (?:SELLER|ZONA|CHOFER|SERVICIO|LOCALIDAD|ESTADO)|AGRUPA\w*|RANKING|ANALIZA\w*)\b",key):
        return ()
    if re.search(r"\b(?:NUMEROS?|DIGITOS?)\b",key) or condition:
        if "REMITO" in key:
            return ("remito",)
        if "GUIA AGENTE" in key:
            return ("agente",)
        if "TELEFONO" in key or "CELULAR" in key or "NUMERO DEL CHOFER" in key:
            return ("telefono",)
        return ("guia",)
    if re.search(r"\b(?:COMAS?|ESPACIOS?|POR LINEA|POR RENGLON)\b",key) and not re.search(r"REMITO|TELEFONO|CELULAR",key):
        return ("guia",)
    requested = re.split(r"\b(?:DE LOS|DE LAS|DE ESOS|DE ESAS|DEL PEDIDO|DE LA GUIA|DE LA LISTA|DEL PRIMER|DEL SEGUND|DEL TERCER)\b",key)[0]
    requested = re.sub(r"\b(?:ZONA (?:NORTE|SUR|OESTE|CABA)|(?:DE|DEL) (?:LA |EL )?(?:ZONA|SELLER|LOCALIDAD|SERVICIO|ESTADO|CHOFER) \w+)\b","",requested)
    return tuple(k for k,pattern in _COLUMNS.items() if re.search(r"\b(?:"+pattern+r")\b",requested))


def simple(key, fields, condition):
    if not fields or re.search(r"\b(?:FLEX|SAME ?DAY|SUR|NORTE|OESTE|CABA|LA PLATA|EN RUTA|EN PUERTA|SELLER \w+)\b",key):
        return False
    return bool(condition or _POSITION.search(key) or _FIRST.search(key) or _PREV.search(key)
                or re.search(r"\b(?:SOLO|UNICAMENTE|NADA MAS|NUMEROS|DE ESOS|DE AHI|ME DISTE|ME PASASTE|COMAS?|ESPACIOS?)\b",key))
