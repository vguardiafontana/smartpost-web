"""Respuestas sin herramientas. Solo el pedido actual puede generar una propuesta."""
from dataclasses import dataclass
import json
import re

from app.core.utils import normalize_text as norm
from app.ia import assistant, cloud, local, insights, planner, memory, presentation


@dataclass(frozen=True)
class Answer:
    text: str
    conversational: bool = False
    numbers: tuple = ()
    notice: str = ""
    selection: insights.Snapshot | None = None


def number_list(text):
    # No convertir a enteros. El orden, las repeticiones y los ceros importan.
    return tuple(re.findall(r"(?<!\w)\d+(?!\w)", text))


def as_numbers(values, key, notice=""):
    if "SIN REPET" in key or "SIN DUPLIC" in key:
        values = tuple(dict.fromkeys(values))
    sep = ", " if "COMA" in key else " " if "ESPACIO" in key else "\n"
    return Answer(sep.join(values), numbers=values, notice=notice)


def transcribe(path, key, share):
    numbers = bool(re.search(r"\b(?:NUMEROS?|DIGITOS?|CIFRAS?)\b", key))
    notice = ""
    if share:
        try:
            raw = cloud.photo(path)
            if not numbers or "?" in raw:
                return Answer(raw, notice="Lectura de Groq. Verificá los caracteres dudosos.")
            if values := number_list(raw):
                return as_numbers(values, key, "Lectura de Groq. Revisá los números.")
        except (ValueError, KeyError, IndexError, OSError):
            pass
        notice = "No pude usar la lectura de Groq. Usé la de Windows. "
    codes, texts, warning = local.photo_parts(path)
    if numbers:
        # Windows puede agregar un espacio dentro del mismo número al aplicar nitidez.
        # Si cada renglón conserva los mismos dígitos, respetar la separación original.
        variants = []
        rows_seen = set()
        for text in texts:
            values = number_list(text)
            rows = tuple("".join(number_list(line)) for line in text.splitlines() if number_list(line))
            if values and rows not in rows_seen and values not in variants:
                variants.append(values)
                rows_seen.add(rows)
            elif values and values not in variants:
                notice = "Revisá la separación de los números. "

        if len(variants) > 1:
            options = [as_numbers(v, key).text for v in variants]
            return Answer("\n\nOtra lectura posible\n".join(options),
                          notice=notice+"Las lecturas no coinciden. Comparalas con la foto.")
        if variants:
            return as_numbers(variants[0], key, notice.strip() or "Revisá los números con la foto.")
        if codes:
            return as_numbers(tuple(codes), key, notice+"Solo pude leer los códigos de barras o QR.")
        return Answer(warning or "No distinguí los números. Probá con un recorte más nítido.", notice=notice)
    lines = list(texts)
    if codes:
        lines.append("Códigos leídos\n" + "\n".join(codes))
    if not lines:
        return Answer(warning or "No distinguí el texto. Probá con un recorte más nítido.", notice=notice)
    if len(texts)>1:
        lines[1]="Otra lectura posible\n"+lines[1]
    return Answer("\n\n".join(lines), notice=notice+"Revisá la transcripción con la foto.")


def chat(text, history, groq, gemini, snapshot=None):
    if not (groq or gemini):
        raise ValueError("Para conversar, activá Groq o Gemini en Ajustes. Podés transcribir números y fotos en esta PC.")
    turns = []
    budget=3800
    for q,r in reversed(history[-5:]):
        if budget < 200:
            break
        item={"pregunta":q[:min(650,budget//2)], "respuesta":r[:min(1300,budget//2)]}
        budget-=sum(map(len,item.values()))
        turns.insert(0,item)
    turns.append({"pregunta":text})
    context = json.dumps(turns, ensure_ascii=False)
    prompt = (
        "Sos el asistente de conversación de SmartPost Desktop. Contestá la última pregunta "
        "con voseo rioplatense. Respondé primero lo que pidió. Conversá con naturalidad y aprovechá "
        "lo que ya dijo, sin volver a pedir datos disponibles ni repetir saludos. Usá párrafos cortos, "
        "listas o negrita cuando ayuden. Si te pide solo un dato, devolvé solo ese dato. "
        "Si algo importante es ambiguo, hacé una pregunta concreta. Podés conversar sobre cualquier tema, "
        "explicar, redactar o analizar texto. Estás en modo conversación, sin herramientas. "
        "No afirmes que consultaste datos privados, enviaste mensajes ni ejecutaste tareas. "
        "SmartPost permite buscar guías, cambiar estados, preparar denuncias, generar etiquetas, "
        "consultar visitas, sacar reportes y enviar mensajes. Esas tareas tienen una confirmación "
        "separada. Si faltan datos reales, no los inventes. Conversación en orden cronológico:\n"
    )
    if snapshot is not None:
        prompt += (f"En la PC hay una selección de {len(snapshot.rows)} pedidos de Epresis en memoria. "
                   "Si la pregunta depende de esa selección, respondé únicamente CONSULTAR_LISTA para que la aplicación "
                   "trabaje localmente con las filas. No pidas que vuelvan a pegar los datos. "
                   "Si es otro tema, contestá normalmente.\n")
    effort="high" if re.search(r"\b(?:RAZONA\w*|EVALUA\w*|COMPARA\w*|ANALIZA\w*|INVESTIGA\w*|ESTRATEGIA|EN PROFUNDIDAD)\b",norm(text)) else "medium"
    reply, _ = cloud.command(prompt + context, gemini, groq, effort=effort)
    if snapshot is not None and norm(reply)=="CONSULTAR LISTA":
        return recall(text, snapshot, groq, gemini)
    if not reply.strip():
        raise ValueError("No recibí una respuesta. Volvé a intentarlo.")
    return Answer(reply.strip(), conversational=True)


def conversational(key):
    key = re.sub(r"^(?:HOLA|BUENAS|BUEN DIA|BUENAS TARDES|BUENAS NOCHES) ", "", key)
    if re.search(r"\b(?:EN RUTA|EN LA PUERTA|EN REPARTO|EN CAMINO|ARRIBADOS|REPROGRAMADOS)\b",key) and re.match(r"^(?:RESUMI|ANALIZA|COMPARA|EXPLICA\w* (?:CUANTOS|CUALES))",key):
        return False
    if re.match(r"^(?:POR QUE|QUE ES|QUE SON|QUE SIGNIFICA|QUE PODES|QUE PUEDO|PARA QUE|HABLEMOS|COMO (?:PUEDO|HAGO|SE|FUNCIONA|ESTAS|USO)|"
                r"EXPLICA\w*|AYUDAME A ENTENDER|CONTAME SOBRE|QUE DIFERENCIA|PARA QUE SIRVE|"
                r"RESUMI\w*|TRADUCI\w*|CORREGI\w*|REESCRIBI\w*|REDACTA\w*|DAME UN EJEMPLO)\b", key):
        return True
    if insights.SUBJECT.search(key) or insights.REPORT.search(key):
        return False
    if re.search(r"\b(?:GUIAS?|REMITOS?|PEDIDOS?|SELLERS?|SELER|CELLER|CELER|ETIQUETAS?|DISTRIBUIDOR\w*|"
                 r"CHOFER\w*|VISITAS?|REPORTES?|INFORMES?|CIERRE|EFECTIVIDAD|DENUNCIA\w*|WHATS ?APP|"
                 r"EN RUTA|EN LA PUERTA|EN PUERTA|FLEX|SAME ?DAY|CLOVER\w*|ARRIBAD\w*|ENTREGAD\w*|"
                 r"REPROGRAMA\w*|ESTADOS?|POD|ZONAS?|(?:DES)?ARCHIVA\w*)\b",key):
        return False
    if re.search(r"\b\d{4,}\b",key) and (not re.search("[A-Z]",key) or
            re.search(r"\b(?:BUSCA|MOSTRA|LISTA|CONSULTA|CAMBIA|PASA|MARCA|PONE|AVISA|MANDA|ENVIA|PEDILE|DECILE|MENSAJE|PRIORI)\w*", key)):
        return False
    return True


def recall(text, snapshot, groq, gemini):
    key=norm(text)
    condition=memory.digits(key)
    fields=memory.projection(key,condition)
    source=memory.positioned(snapshot,key)
    # El prefijo no es una guía completa, aun si tiene cuatro o más dígitos.
    clean=key if not condition else key[:condition.start()]+" "+key[condition.end():]
    formatting = presentation.REFORMAT.search(key) or re.search(r"\b(?:SACA\w*|QUITA\w*|OCULTA\w*|SIN) ",key)
    local_format = formatting and not re.search(r"\b(?:DE ZONA|DEL SELLER|DE LA PLATA|DE FLEX|DE SAME DAY|CUANTOS|AGRUPA\w*|POR ZONA|POR SERVICIO|ANALIZA\w*)\b",key)
    columns = presentation.requested(key)
    if local_format or memory.simple(key,fields,condition):
        opts=insights.shape(key,{})
        opts["ids"]=re.findall(r"\b\d{4,}\b",clean)
    else:
        opts=planner.interpret(clean,groq or gemini,gemini,groq,followup=snapshot.presentation or True)
        if opts["action"]!="buscar":
            return Answer(opts.get("note") or "No pude interpretar el filtro. Probá con «Agrupalos por seller».")
    subset=insights.filter_snapshot(source,opts)
    if condition:
        col=fields[0] if fields else "guia"
        subset.rows=[row for row in subset.rows if memory.matches(row[col],condition)]
    if opts.get("view")=="lista":
        if fields and not opts.get("groups") and not formatting and opts.get("layout")!="fichas":
            opts["fields"]=columns if len(columns)>1 and not condition and len(fields)>1 else fields
        if local_format and not opts.get("order") and not opts["fields"] and fields and opts.get("layout")!="fichas":
            opts["fields"]=columns if len(columns)>1 else fields
        presentation.continue_format(key,opts,snapshot.presentation)
    notice="Sobre la última selección de Epresis. Para actualizarla, volvé a pedir la lista."
    if not snapshot.fresh():
        notice="La lista tiene más de 15 minutos. Son datos anteriores. Volvé a consultar para actualizarlos."
    if not subset.rows:
        return Answer("No encontré coincidencias en esa lista.",notice=notice)
    values=opts.get("fields",())
    if len(values)==1 and values[0] in ("guia","remito","agente","telefono") and opts.get("view")=="lista" and not opts.get("groups"):
        numbers=tuple(row[values[0]] for row in subset.rows[:opts.get("limit") or None] if row[values[0]])
        if not numbers:
            return Answer("Ese dato no figura en la lista consultada.",notice=notice)
        subset.presentation={"fields":values,"layout":"numeros"}
        result=as_numbers(numbers,key).text
    else:
        result=insights.analyze(subset,opts,text,groq,gemini)
    if not snapshot.fresh() and not (len(values)==1 and opts.get("view")=="lista"):
        result="Datos de hace más de 15 minutos.\n"+result
    return Answer(result, notice=notice,selection=subset)


async def respond(text, groq=False, gemini=False, photo=None, share=False, history=(), previous=(), snapshot=None, selections=(), turns=()):
    key = norm(text)
    if photo:
        # Una imagen jamás origina una tarea ni se incluye en el contexto del chat.
        return transcribe(photo, key, share and groq)
    if turns and re.fullmatch(r"(?:Y |DECIME |RECORDAME )?(?:QUE TE (?:PREGUNTE|PEDI|DIJE)|CUAL FUE MI (?:ULTIMA|PRIMERA) (?:PREGUNTA|CONSULTA))(?: ANTES| RECIEN| AL PRINCIPIO)?",key):
        question=turns[0 if "PRIMERA" in key or "AL PRINCIPIO" in key else -1][0]
        return Answer(question)
    if turns and re.fullmatch(r"(?:REPETI\w*|DAME|MOSTRA\w*|COPIA\w*) (?:TU |LA )?(?:ULTIMA RESPUESTA|RESPUESTA ANTERIOR|LO ANTERIOR)",key):
        return turns[-1][1]
    if turns and re.search(r"\b(?:DE LA FOTO|DE LA IMAGEN|QUE TRANSCRIBISTE)\b",key) and not insights.TASK.search(key):
        reading=next((a for q,a in reversed(turns) if "·  Foto" in q),None)
        if reading:
            if re.search(r"\b(?:NUMEROS?|DIGITOS?)\b",key) or memory.digits(key):
                numbers=reading.numbers or number_list(reading.text)
                values=tuple(n for n in numbers if memory.matches(n,memory.digits(key)))
                return as_numbers(values,key) if values else Answer("No encontré esos números en la transcripción.")
            return reading
    snapshot=memory.choose(key,snapshot,selections)
    condition=memory.digits(key)
    if previous and condition and not insights.TASK.search(key) and not insights.REPORT.search(key) and not re.search(r"\b(?:GUIAS?|REMITOS?|PEDIDOS?)\b",key):
        values=tuple(v for v in previous if memory.matches(v,condition))
        return as_numbers(values,key) if values else Answer("No encontré coincidencias entre esos números.")
    if previous and not insights.TASK.search(key) and not insights.SUBJECT.search(key) and re.search(r"\b(?:COMAS?|ESPACIOS?|SIN DUPLICADOS|SIN REPETIR|POR LINEA|POR RENGLON)\b",key) and not number_list(text):
        return as_numbers(previous,key)
    if memory.reference(key,snapshot):
        return recall(text,snapshot,groq,gemini)
    wants_numbers = re.search(r"\b(?:NUMEROS?|DIGITOS?|CIFRAS?)\b",key)
    if re.search(r"\b(?:TRANSCRIB\w*|TRANSCRIPCION|EXTRAE\w*|COPIA\w*|SEPARA\w*)\b",key) and (
            wants_numbers or re.search(r"\bTRANSCRIB\w*",key)):
        values = number_list(text)
        if values and (wants_numbers or not re.search(r"PALABRAS?|TEXTO|DIRECCION",key)):
            return as_numbers(values, key)
        if wants_numbers and not values and previous:
            return as_numbers(previous, key)
        if wants_numbers and not values and not previous and not re.search(r"\b(?:UNO|DOS|TRES|CUATRO|CINCO|SEIS|SIETE|OCHO|NUEVE|CERO)\b",key):
            return Answer("Adjuntá una foto o pegá los números junto con el pedido.")
        if not values or not wants_numbers:
            return chat(text, history, groq, gemini, snapshot)
    if previous and key in {"CUANTOS SON","CUANTOS HAY","CUANTOS NUMEROS HAY","CUANTOS NUMEROS SON"}:
        return Answer(f"Hay {len(previous)} números, de los cuales {len(set(previous))} son distintos.", numbers=previous)
    if conversational(key):
        return chat(text, history, groq, gemini, snapshot)
    try:
        return await assistant.prepare(text, groq, gemini)
    except assistant.NotATask:
        return chat(text, history, groq, gemini, snapshot)
