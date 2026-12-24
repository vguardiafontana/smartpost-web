"""Resolver nombres de dictado contra clientes reales, sin aceptar aproximaciones en silencio."""
from difflib import SequenceMatcher
import re

from app.core.utils import normalize_text as norm
from app.reportes.desktop_sellers import apply_desktop_sellers


def key(text):
    return re.sub(r" (?:S ?R ?L|S ?A ?S?|S C)$","",norm(text)).replace(" ","")


def names(record):
    return {key(x) for x in [record["seller"],record.get("expected_empresa") or "",
                              *(record.get("aliases") or [])] if x}


def from_prompt(text, hint="", city=""):
    text = re.split(r"\b(?:DICIENDO|AVISANDO|QUE DIGA)\b",norm(text))[0]
    # El nombre literal tiene prioridad sobre la corrección del modelo.
    mark = re.search(r"\b(?:SELLER|SELER|CELLER|CELER|VENDEDOR|DEL CLIENTE)\s+",text)
    if mark:
        tail = text[mark.end():]
    elif hint and norm(hint) and norm(hint) in text:
        return norm(hint)
    else:
        match = re.search(r"\b(?:PEDIDOS?|GUIAS?|ENVIOS?|ARRIBAD[OA]S?)(?: ARRIBAD[OA]S?| EN RUTA)? (?:DE|DEL) (.+)",text)
        if not match:
            return ""
        tail = match[1]
        if re.match(r"(?:LA PLATA|LA LOCALIDAD|LOCALIDAD|HOY|AYER|ZONA|CABA|LA ZONA|ESTA|ESTE|TODOS|FLEX|SAME DAY|\d+)\b",tail):
            return ""
    query = re.split(r"\b(?:QUE|CON ESTADO|EN ESTADO|FIGUR\w*|ESTAN|ESTEN|ARRIBAD[OA]S?|EN RUTA|EN LA PUERTA|DE HOY|HOY|DE AYER|DE ZONA|ZONA|DEL DIA|PARA HOY|Y QUE|DEL SERVICIO|CON SERVICIO|SERVICIO|FLEX|SAME DAY|ENTREGAD[OA]S?|REPROGRAMADOS|EN LA LOCALIDAD)\b",tail)[0]
    if not mark and city and norm(city) == query.strip():
        return ""
    return query.strip()


async def clients(api):
    catalog = {}
    page = 1
    while True:
        response = await api.request.get(api._url(api.settings["client_search_path"]),
            params={"search":"","page":str(page),"per_page":"500"},
            headers={"Accept":"application/json","Referer":api.referer},
            timeout=api.settings["request_timeout_ms"])
        data = await api._json_response(response, "listar sellers")
        before = len(catalog)
        for row in data["data"]:
            if row.get("id") and row.get("empresa"):
                catalog[str(row["id"])] = str(row["empresa"]).strip()
        if page >= int(data["last_page"]):
            break
        if len(catalog) == before:
            raise ValueError("No se pudo completar la lista de sellers. Volvé a consultar.")
        page += 1
    return catalog


def rank(query, catalog, cfg):
    target = key(query)
    if not target:
        return None, []
    aliases = {cid:{key(title)} for cid,title in catalog.items()}
    for rec in apply_desktop_sellers(cfg)["sellers"]:
        values = names(rec)
        for cid in aliases:
            if str(rec.get("cliente_id") or "") == cid or (
                    not rec.get("cliente_id") and key(catalog[cid]) in values):
                aliases[cid].update(values)
    exact = [cid for cid,values in aliases.items() if target in values]
    if len(exact)==1:
        return exact[0], []
    if exact:
        return None,exact
    scores = []
    for cid,values in aliases.items():
        values = values | {key(n) for n in re.split(r"\s+-\s+|[(/]",catalog[cid])}
        score = max(SequenceMatcher(None,target,v).ratio() for v in values)
        if len(target)>=4 and any(v.startswith(target) for v in values):
            score = max(.8,score)
        if score>=.68 and len(target)>=3:
            scores.append((score,cid))
    return None,[cid for _,cid in sorted(scores,reverse=True)[:5]]


async def resolve(api,plan):
    o=plan.options
    catalog=await clients(api)
    chosen=o.get("choice")
    if chosen:
        cid,title=chosen
        if catalog.get(cid)!=title:
            raise ValueError("Cambió el seller. Volvé a elegirlo.")
    else:
        cid,similar=rank(o["seller"],catalog,plan.cfg)
        if not cid:
            if not similar:
                raise ValueError(f"No encontré ningún seller parecido a «{o['seller']}» en Epresis. Corregí el nombre.")
            plan.suggestions=[(i,catalog[i]) for i in similar]
            return False
    o["seller_id"]=cid
    o["seller"]=catalog[cid]
    return True
