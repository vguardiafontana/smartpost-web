"""Operaciones de equipo. WhatsApp se abre en el dispositivo del usuario."""
import asyncio
import base64
from contextlib import closing
from dataclasses import asdict
from datetime import date
import logging
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from uuid import uuid4

from fastapi import Cookie, HTTPException, Response

from app.core.config import load_config
from app.core.dates import operation_date
from app.incidencias.history import History
from app.incidencias.model import (ADDRESS, RETURNS, DEFAULTS, ISSUES, IncidentError,
    batches, return_rows, return_summary, totals, management_stage)
from app.web.incident_store import Conflict, IncidentStore
from app.web.security import COOKIE_NAME

LOG = logging.getLogger("SmartPost.Web.Equipo")


def period(body):
    start = date.fromisoformat(body.get("start") or operation_date().isoformat())
    end = date.fromisoformat(body.get("end") or start.isoformat())
    if end < start:
        raise IncidentError("La fecha final debe ser igual o posterior al inicio.")
    return start, end


def encoded(source):
    return base64.b64encode(source).decode("ascii")


async def incidents(store, body):
    module = body["module"]
    start, end = period(body)
    current = start == end == operation_date()
    images = {}
    with TemporaryDirectory() as tmp, closing(History(Path(tmp)/"view.db")) as db:
        db.receive(store.exchange(module,start,end))
        if body.get("refresh"):
            from app.descarga.session import report_session
            from app.incidencias.epresis import refresh
            async with report_session(load_config(), LOG, False) as browser:
                _, images = await refresh(browser,db,module,start,end,lambda _:None)
            db.receive(store.exchange(module,start,end,db.outgoing(module)))
        rows = db.read(module,start,end)
        unknown = sum(not row.verified for row in rows)
        if module == RETURNS:
            rows = return_rows(rows)
        template = body.get("template") or DEFAULTS[module]
        messages = []
        if current:
            for group, text in batches(module,rows,template):
                messages.append(dict(name=group[0].name,phone=group[0].phone,text=text,
                                     guides=[r.guide for r in group]))
        history = {}
        for entry in db.conn.execute("""SELECT guide, sent_at, message FROM route_incidents
                WHERE module=? AND delivery='sent' ORDER BY sent_at""",(module,)):
            history[entry["guide"]] = dict(entry)
        return dict(rows=[dict(asdict(r), result=r.result, motive=ISSUES[r.issue], stage=management_stage(r),
                               notified=r.notified, image=encoded(images.get(r.key,b"")), notice=history.get(r.guide))
                          for r in rows], messages=messages, counts=totals(rows), template=template,
                    unknown=unknown, summary=return_summary(rows,start,end) if module==RETURNS else "")


async def night_job(body, state):
    from app.nocturnos import service as night
    start,end=period(body)
    kind = body.get("service","flex")
    action = body["action"]
    if kind not in (*night.SERVICES, night.ALL):
        raise ValueError
    if action=="counts":
        door,route=await night.clover(start,end,kind,session=state.setdefault("clover",{}))
        return dict(door=door, route=route)
    if action=="night":
        states = set(body["states"])
        if not states or not states <= {night.DOOR,night.ROUTE}:
            raise ValueError
        rows=await night.analyze(start,end,kind,states,lambda _:None)
        payload=[dict(guide=r.guide,receipt=r.receipt,agent=r.agent,state=night.STATES.get(r.state),
                      address=r.address,customer=r.customer,seller=r.seller,kind=r.kind,
                      image=encoded(r.image),target=r.target,editable=r.editable(),detail=r.detail) for r in rows]
        for row in rows:
            row.image=b""
        state["night"]={r.guide:r for r in rows}
        return dict(rows=payload, targets=night.TARGETS)
    if action=="changeNight":
        data=state.pop("night",{})
        chosen=[]
        for guide,target in body["changes"].items():
            if guide not in data or target not in night.TARGETS:
                raise IncidentError("Actualizá las etiquetas antes de cambiar estados.")
            row=data[guide]
            row.target=target
            chosen.append(row)
        return dict(rows=await night.apply_changes(chosen))
    from app.nocturnos.reports import produce, caption
    hour = int(body["hour"])
    with TemporaryDirectory() as tmp:
        night.web_exports.set(Path(tmp))
        path,info=await produce(load_config(),hour,start,end,kind,state.setdefault("clover",{}),send=False)
        files = [path]+[f for f in sorted(path.parent.glob("*.png")) if f!=path]+list(path.parent.glob("*.xlsx"))
        return dict(info=info, caption=caption(load_config(),hour,kind),
                    files=[dict(name=f.name,data=encoded(f.read_bytes())) for f in files])


async def assistant_job(body,state):
    from app.ia import assistant, cloud, conversation
    cloud.web_keys.set({key:body.get(key) for key in ("gemini","groq")})
    turns=state.setdefault("turns",[])
    if body["action"]=="confirmAI":
        prompt,plan = state.pop("proposal")
        opts=plan.options
        action=opts["action"]
        if action in ("mensaje","directo"):
            assistant.claim(plan)
            return dict(messages=[dict(name=d["chofer"],phone=d["telefono"],text=d["texto"])
                                  for _,d in plan.items])
        if action in ("21","23","sd"):
            assistant.claim(plan)
            from datetime import timedelta
            hour,kind=plan.items[0][1]
            day=opts["day"]
            return await night_job(dict(action="exportNight",hour=hour,service=kind,
                                        start=day.isoformat(),end=(day+timedelta(days=1)).isoformat()),state)
        if action in ("denuncia","reportes","ruta_sd","etiquetas","sitio","descargas","zona"):
            assistant.claim(plan)
            return dict(open=action, ids=opts.get("ids",[]), text=assistant.summary(plan))
        if action not in ("buscar","distribuidor","estado","fotos","conteo"):
            raise IncidentError("Esta operación necesita SmartPost Desktop.")
        text,_ = await assistant.execute(plan)
        answer=conversation.Answer(text,selection=getattr(plan,"snapshot",None))
    else:
        state.pop("proposal",None)
        prompt=body["prompt"].strip()
        if not prompt or len(prompt)>5000:
            raise IncidentError("Escribí un pedido de hasta 5.000 caracteres.")
        if body.get("photo"):
            if not body.get("groq"):
                raise IncidentError("Ingresá tu clave de Groq para transcribir una foto.")
            with TemporaryDirectory() as tmp:
                img=Path(tmp)/"photo.jpg"
                img.write_bytes(base64.b64decode(body["photo"],validate=True))
                answer=conversation.Answer(cloud.photo(img))
        else:
            answer=await conversation.respond(prompt,bool(body.get("groq")),bool(body.get("gemini")),
                history=[(q,a.text) for q,a in turns if a.conversational],turns=turns,
                previous=turns[-1][1].numbers if turns else (),snapshot=state.get("snapshot"))
            if not isinstance(answer,conversation.Answer):
                state["proposal"]=(prompt,answer)
                text=assistant.summary(answer).replace("Enviar por WhatsApp","Preparar para WhatsApp")
                return dict(proposal=text)
    if answer.selection is not None:
        state["snapshot"]=answer.selection
    turns.append((prompt,answer))
    del turns[:-6]
    return dict(text=answer.text)


async def run_operation(store, body, state):
    action = body["action"]
    if action=="incidents":
        return await incidents(store,body)
    if action=="distributor":
        from app.mensajes_choferes.distribuidores import buscar_distribuidores
        text=body["query"].strip()
        if not 2 <= len(text) <= 120:
            raise IncidentError("Escribí un apellido o DNI.")
        return dict(rows=await buscar_distribuidores(load_config(),text))
    if action in ("arrival","applyArrival"):
        from app.cambio_estado import service
        from app.cambio_estado.states import STATE_BY_ID
        if action=="arrival":
            ids=service.extract_identifiers(body["ids"])
            if not 1<=len(ids)<=250 or body["target"] not in STATE_BY_ID:
                raise IncidentError("Elegí un estado y entre 1 y 250 pedidos.")
            rows=await service.analyze_identifiers(load_config(),ids,LOG)
            state["arrival"]=(monotonic(),rows,body["target"])
            return dict(rows=rows)
        created,rows,target=state.pop("arrival")
        if monotonic()-created>300 or target!=body["target"]:
            raise IncidentError("Volvé a consultar los pedidos.")
        return dict(rows=await service.apply_state_change(load_config(),rows,target,LOG))
    from app.nocturnos import service as night
    night.web_clover.set((body.get("email",""),body.get("password","")))
    if action in ("counts","night","changeNight","exportNight"):
        return await night_job(body,state)
    if action in ("assistant","confirmAI"):
        return await assistant_job(body,state)
    raise ValueError

def register_operations(app, require_auth, operation_lock):
    store = IncidentStore()
    sessions = {}
    tasks = {}

    def fail(exc):
        if isinstance(exc, Conflict):
            return HTTPException(409,str(exc))
        if isinstance(exc,IncidentError):
            return HTTPException(400,str(exc))
        if isinstance(exc,(ValueError,TypeError,KeyError)):
            return HTTPException(400,"Revisá los datos y volvé a consultar.")
        return HTTPException(503,"No pude sincronizar. Revisá la conexión con el servidor.")

    @app.post("/api/incidents/sync")
    def sync(body: dict, response: Response, session: str | None=Cookie(None,alias=COOKIE_NAME)):
        require_auth(session)
        response.headers["Cache-Control"]="no-store"
        try:
            records=body.get("records",[])
            if not isinstance(records,list) or len(records)>300 or len(json.dumps(body))>6_000_000:
                raise ValueError
            return {"records":store.exchange(body["module"],*period(body),records,
                                            reserve=body.get("reserve"),finish=body.get("finish"))}
        except Exception as exc:
            raise fail(exc) from None

    def execute(body, state):
        if not operation_lock.acquire(blocking=False):
            return {"error":"Hay otra consulta en curso. Volvé a intentar en unos segundos."}
        try:
            return asyncio.run(run_operation(store,body,state))
        except Exception as exc:
            from app.nocturnos.service import NightError
            if isinstance(exc,(IncidentError,NightError)) or type(exc) is ValueError:
                return {"error":str(exc)[:390] or "Revisá los datos ingresados."}
            return {"error":"No pude completar la operación. Revisá tu acceso y volvé a consultar."}
        finally:
            operation_lock.release()

    @app.post("/api/ops")
    async def start(body: dict, session: str | None=Cookie(None,alias=COOKIE_NAME)):
        require_auth(session)
        import hashlib
        owner=hashlib.sha256(session.encode()).hexdigest()
        key=(owner,str(body.get("tab",""))[:48])
        if len(json.dumps(body))>6_000_000:
            raise HTTPException(413,"Reducí el tamaño de la imagen.")
        now=monotonic()
        for old in list(sessions):
            if now-sessions[old]["at"]>1200:
                sessions.pop(old)
        if len(sessions)>100 or len(tasks)>=20:
            raise HTTPException(429,"Esperá unos segundos antes de volver a consultar.")
        state=sessions.setdefault(key,{})
        state["at"]=now
        if body.get("action")=="reset":
            sessions.pop(key,None)
            return {"ok":True}
        task_id=uuid4().hex
        task=asyncio.create_task(asyncio.to_thread(execute,body,state))
        tasks[task_id]=(owner,task)
        task.add_done_callback(lambda t: asyncio.get_running_loop().call_later(180,tasks.pop,task_id,None))
        return {"job":task_id}

    @app.get("/api/ops/{job}")
    async def result(job:str, response:Response, session:str | None=Cookie(None,alias=COOKIE_NAME)):
        require_auth(session)
        import hashlib
        response.headers["Cache-Control"]="no-store"
        owner,task=tasks.get(job,(None,None))
        if owner!=hashlib.sha256(session.encode()).hexdigest():
            raise HTTPException(404,"La consulta venció. Volvé a buscar.")
        if not task.done():
            return {"waiting":True}
        tasks.pop(job,None)
        return task.result()
