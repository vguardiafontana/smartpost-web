from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime
from collections import defaultdict, deque
from pathlib import Path
from typing import Any, Callable

from fastapi import Cookie, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, Response as FastAPIResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.cambio_estado.service import analyze_identifiers, extract_identifiers
from app.cambio_estado.states import STATES, STATE_BY_ID
from app.busqueda_guias.service import search_shipments, extract_identifiers as extract_search_identifiers
from app.core.config import load_config, resolve_path
from app.core.dates import operation_date
from app.core.logging import setup_logging
from app.descarga import credentials
from app.web.epresis_settings import WebCredentials, check_login
from app.web.jobs import JobManager
from app.web.report_jobs import ReportJobManager
from app.web.visit_photo_jobs import VisitPhotoJobs
from app.web.security import (
    COOKIE_NAME,
    WebSecuritySettings,
    create_session_token,
    validate_session_token,
    verify_pin,
)


STATIC_DIR = Path(__file__).resolve().parent / "static"


class LoginBody(BaseModel):
    pin: str = Field(min_length=1, max_length=64)


class PreviewBody(BaseModel):
    text: str = Field(default="", max_length=20000)
    state_id: int
    date: str | None = None


class ConfirmBody(BaseModel):
    preview_id: str


class StartJobBody(PreviewBody):
    request_id: uuid.UUID
    groups: list[PreviewBody] | None = Field(default=None, max_length=25)


class SearchGuidesBody(BaseModel):
    text: str = Field(default="", max_length=20000)


class LabelSearchBody(SearchGuidesBody):
    request_id: uuid.UUID | None = None


class DriverPhoneBody(BaseModel):
    phone: str = Field(default="", max_length=100)


class SellerBody(BaseModel):
    original: str | None = None
    seller: str = Field(min_length=1, max_length=100)
    client: str = Field(min_length=1, max_length=200)
    days: list[int] = Field(min_length=1, max_length=7)


class SellerDeleteBody(BaseModel):
    seller: str


class ReportFilterOptionsBody(BaseModel):
    visitas: bool
    sameday: bool
    custom: list[dict[str, Any]] = Field(default_factory=list, max_length=30)


class ReportGenerateBody(BaseModel):
    route_only: bool = False
    date: str = Field(min_length=10, max_length=10)


class LabelsBody(BaseModel):
    request_id: uuid.UUID
    pedidos: list[dict[str, Any]] = Field(min_length=1, max_length=100)


def _search_guides_sync(operation_lock: threading.Lock, identifiers: list[str], *, for_labels: bool = False) -> list[dict[str, Any]]:
    cfg = load_config()
    with operation_lock:
        run_id = time.strftime("web_busqueda_%Y%m%d_%H%M%S")
        logger = setup_logging(resolve_path(cfg, "logs"), run_id, False)
        rows = asyncio.run(search_shipments(cfg, identifiers, logger.getChild("WEB_BUSQUEDA_GUIAS"), for_labels=for_labels))
    return [dict(r) for r in rows]


def _same_state(row: dict[str, Any], state_id: int) -> bool:
    current_state_id = row.get("current_state_id")
    try:
        if current_state_id not in (None, "") and int(current_state_id) == int(state_id):
            return True
    except Exception:
        pass
    current = str(row.get("current_state") or "").strip().casefold()
    target = str(STATE_BY_ID[int(state_id)]).strip().casefold()
    return bool(current and current == target)


def _preview_sync(operation_lock: threading.Lock, identifiers: list[str], state_id: int) -> list[dict[str, Any]]:
    cfg = load_config()
    with operation_lock:
        run_id = time.strftime("web_preview_%Y%m%d_%H%M%S")
        logger = setup_logging(resolve_path(cfg, "logs"), run_id, False)
        rows = asyncio.run(analyze_identifiers(cfg, identifiers, logger.getChild("WEB_PREVIEW")))
    out: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        item["already_assigned"] = item.get("resolution_status") == "resolved" and _same_state(item, state_id)
        out.append(item)
    return out


def create_app(
    *,
    security: WebSecuritySettings | None = None,
    manager: JobManager | None = None,
    preview_runner: Callable[[list[str], int], list[dict[str, Any]]] | None = None,
    search_runner: Callable[[list[str]], list[dict[str, Any]]] | None = None,
    report_manager: ReportJobManager | None = None,
    visit_photo_manager: VisitPhotoJobs | None = None,
    denuncia_runner: Callable[[list[str]], dict[str, Any]] | None = None,
    label_manager=None,
    label_search_runner: Callable[[list[str]], list[dict[str, Any]]] | None = None,
) -> FastAPI:
    security = security or WebSecuritySettings.from_env()
    operation_lock = manager.operation_lock if manager else threading.Lock()
    manager = manager or JobManager(operation_lock=operation_lock)
    preview_runner = preview_runner or (lambda ids, sid: _preview_sync(operation_lock, ids, sid))
    search_runner = search_runner or (lambda ids: _search_guides_sync(operation_lock, ids))
    label_search_runner = label_search_runner or (lambda ids: _search_guides_sync(operation_lock, ids, for_labels=True))
    from app.web.etiquetas_jobs import LabelSearchJobs
    label_search_jobs = LabelSearchJobs(label_search_runner)
    if denuncia_runner is None:
        from app.web.denuncias import buscar_denuncia
        denuncia_runner = lambda ids: buscar_denuncia(load_config(), ids, operation_lock)
    report_manager = report_manager or ReportJobManager(operation_lock=operation_lock)
    visit_photo_manager = visit_photo_manager or VisitPhotoJobs(operation_lock)
    if label_manager is None:
        from app.web.etiquetas_jobs import LabelJobs
        label_manager = LabelJobs(operation_lock)

    access = WebCredentials(security.session_secret)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        previous = credentials.web_provider
        credentials.web_provider = access
        manager.start()
        report_manager.start()
        try:
            yield
        finally:
            report_manager.stop()
            manager.stop()
            credentials.web_provider = previous

    app = FastAPI(title="SmartPost Web", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    app.state.manager = manager
    app.state.security = security
    app.state.preview_runner = preview_runner
    app.state.search_runner = search_runner
    app.state.report_manager = report_manager
    app.state.visit_photo_manager = visit_photo_manager
    app.state.label_manager = label_manager
    app.state.previews: dict[str, dict[str, Any]] = {}
    app.state.login_attempts: dict[str, deque[float]] = defaultdict(deque)

    def require_auth(session: str | None) -> None:
        if not validate_session_token(session, security.session_secret):
            raise HTTPException(status_code=401, detail="Sesión no válida")

    from app.web.operations import register_operations
    register_operations(app, require_auth, operation_lock)

    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/healthz")
    async def healthz() -> dict[str, Any]:
        """Healthcheck público mínimo para Render/UptimeRobot; no expone secretos."""
        return {"ok": True, "storage": getattr(manager, "storage_backend", "custom")}

    @app.get('/api/report-filters')
    async def get_report_filters(smartpost_session: str | None = Cookie(default=None, alias=COOKIE_NAME)):
        require_auth(smartpost_session)
        from app.web.report_sellers import filter_options
        return await asyncio.to_thread(filter_options)

    @app.post('/api/report-filters')
    async def set_report_filters(body: ReportFilterOptionsBody, smartpost_session: str | None = Cookie(default=None, alias=COOKIE_NAME)):
        require_auth(smartpost_session)
        from app.web.report_sellers import save_filter_options
        try:
            return await asyncio.to_thread(save_filter_options, body.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

    @app.get("/api/session")
    async def session_status(smartpost_session: str | None = Cookie(default=None, alias=COOKIE_NAME)) -> dict[str, Any]:
        require_auth(smartpost_session)
        return {"authenticated": True, "today": operation_date().isoformat()}

    @app.get("/api/settings/epresis")
    def epresis_status(response: Response, smartpost_session: str | None = Cookie(default=None, alias=COOKIE_NAME)):
        require_auth(smartpost_session)
        response.headers["Cache-Control"] = "no-store"
        try:
            user, password, _ = access.current()
        except RuntimeError:
            raise HTTPException(503, "No pude leer el acceso a Epresis. Volvé a intentar.") from None
        return {"user": user, "configured": bool(user and password)}

    @app.post("/api/settings/epresis")
    async def update_epresis(request: Request, response: Response,
                             smartpost_session: str | None = Cookie(default=None, alias=COOKIE_NAME)):
        require_auth(smartpost_session)
        response.headers["Cache-Control"] = "no-store"
        if (request.headers.get("content-type", "").split(";")[0].strip() != "application/json"
                or request.headers.get("sec-fetch-site", "same-origin") != "same-origin"):
            raise HTTPException(403, "Abrí Configuración desde SmartPost.")
        # Evitar que errores de validación de FastAPI devuelvan la clave escrita.
        try:
            body = await request.json()
            user = body["user"].strip()
            password = body["password"]
            if not user or len(user) > 254 or not isinstance(password, str) or len(password) > 512:
                raise ValueError
        except (TypeError, ValueError, KeyError, AttributeError):
            raise HTTPException(400, "Revisá el usuario y la contraseña.") from None
        if not operation_lock.acquire(blocking=False):
            raise HTTPException(409, "Epresis está ocupado. Esperá a que termine la tarea y volvé a intentar.")
        try:
            if not password:
                old_user, old_password, _ = await asyncio.to_thread(access.current)
                if user != old_user or not old_password:
                    raise HTTPException(400, "Ingresá la contraseña del usuario que elegiste.")
                return {"ok": True}
            try:
                await check_login(user, password)
            except Exception:
                raise HTTPException(422, "No pude iniciar sesión en Epresis. Revisá los datos y la conexión. Conservé el acceso anterior.") from None
            await asyncio.to_thread(access.save, user, password)
            return {"ok": True}
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(503, "No pude guardar el acceso. Volvé a intentar.") from None
        finally:
            operation_lock.release()

    @app.post("/api/auth/login")
    async def login(body: LoginBody, request: Request, response: Response) -> dict[str, bool]:
        host = request.client.host if request.client else "unknown"
        now = time.time()
        attempts = app.state.login_attempts[host]
        while attempts and now - attempts[0] > 300:
            attempts.popleft()
        if len(attempts) >= 5:
            raise HTTPException(status_code=429, detail="Demasiados intentos. Esperá unos minutos.")
        if not verify_pin(body.pin, security.pin):
            attempts.append(now)
            raise HTTPException(status_code=401, detail="PIN incorrecto")
        attempts.clear()
        token = create_session_token(security.session_secret, security.session_ttl_seconds)
        response.set_cookie(
            COOKIE_NAME,
            token,
            max_age=security.session_ttl_seconds,
            httponly=True,
            secure=True,
            samesite="strict",
            path="/",
        )
        return {"ok": True}

    @app.post("/api/auth/logout")
    async def logout(response: Response) -> dict[str, bool]:
        response.delete_cookie(COOKIE_NAME, path="/")
        return {"ok": True}

    @app.get("/api/states")
    async def states(smartpost_session: str | None = Cookie(default=None, alias=COOKIE_NAME)) -> dict[str, Any]:
        require_auth(smartpost_session)
        return {"states": [{"id": sid, "label": label} for sid, label in STATES]}

    @app.get("/api/report-sellers")
    async def report_sellers(smartpost_session: str | None = Cookie(default=None, alias=COOKIE_NAME)):
        require_auth(smartpost_session)
        from app.web.report_sellers import list_sellers
        return {"sellers": await asyncio.to_thread(list_sellers)}

    @app.post("/api/report-sellers")
    async def save_report_seller(body: SellerBody, smartpost_session: str | None = Cookie(default=None, alias=COOKIE_NAME)):
        require_auth(smartpost_session)
        from app.web.report_sellers import update_seller
        try:
            return {"sellers": await asyncio.to_thread(update_seller, body.original, body.seller, body.client, body.days)}
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(404, "Seller no encontrado") from exc

    @app.post("/api/report-sellers/delete")
    async def remove_report_seller(body: SellerDeleteBody, smartpost_session: str | None = Cookie(default=None, alias=COOKIE_NAME)):
        require_auth(smartpost_session)
        from app.web.report_sellers import delete_seller
        try:
            return {"sellers": await asyncio.to_thread(delete_seller, body.seller)}
        except KeyError as exc:
            raise HTTPException(404, "Seller no encontrado") from exc

    @app.post("/api/report-jobs")
    async def create_report_job(body: ReportGenerateBody, smartpost_session: str | None = Cookie(default=None, alias=COOKIE_NAME)) -> dict[str, Any]:
        require_auth(smartpost_session)
        try:
            datetime.strptime(body.date, "%Y-%m-%d")
        except ValueError:
            raise HTTPException(status_code=400, detail="Fecha inválida")
        if body.route_only:
            return await asyncio.to_thread(report_manager.create_job, body.date, True)
        return await asyncio.to_thread(report_manager.create_job, body.date)

    @app.get("/api/report-jobs/{job_id}")
    async def get_report_job(job_id: str, smartpost_session: str | None = Cookie(default=None, alias=COOKIE_NAME)) -> dict[str, Any]:
        require_auth(smartpost_session)
        job = await asyncio.to_thread(report_manager.get_job, job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Generación no encontrada")
        public = dict(job)
        if public.get("error"):
            public["error"] = "La generación tuvo un error. Revisá el log del servidor o reintentá."
        return public

    @app.post("/api/report-jobs/{job_id}/retry")
    async def retry_report_job(job_id: str, smartpost_session: str | None = Cookie(default=None, alias=COOKIE_NAME)) -> dict[str, Any]:
        require_auth(smartpost_session)
        try:
            return await asyncio.to_thread(report_manager.retry, job_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="Generación no encontrada")

    @app.get("/api/report-jobs/{job_id}/artifacts/{artifact_id}")
    async def download_report_artifact(job_id: str, artifact_id: str, smartpost_session: str | None = Cookie(default=None, alias=COOKIE_NAME)):
        require_auth(smartpost_session)
        meta, data = await asyncio.to_thread(report_manager.get_artifact, job_id, artifact_id)
        if not meta or data is None:
            raise HTTPException(status_code=404, detail="Archivo no encontrado")
        filename = str(meta.get("filename") or "smartpost.xlsx").replace('"', "")
        return FastAPIResponse(content=data, media_type=str(meta.get("content_type") or "application/octet-stream"), headers={"Content-Disposition": f'attachment; filename="{filename}"'})

    @app.post("/api/visit-photo-jobs")
    async def create_visit_photo_job(smartpost_session: str | None = Cookie(default=None, alias=COOKIE_NAME)) -> dict[str, Any]:
        require_auth(smartpost_session)
        return visit_photo_manager.create()

    @app.get("/api/visit-photo-jobs/{job_id}")
    async def get_visit_photo_job(job_id: str, smartpost_session: str | None = Cookie(default=None, alias=COOKIE_NAME)) -> dict[str, Any]:
        require_auth(smartpost_session)
        job = visit_photo_manager.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="La consulta venció o el servidor se reinició. Volvé a consultar.")
        return job

    @app.post('/api/etiquetas/buscar')
    async def buscar_pedidos_etiquetas(body: LabelSearchBody, response: Response,
                                      smartpost_session: str | None = Cookie(default=None, alias=COOKIE_NAME)):
        require_auth(smartpost_session)
        identifiers = extract_identifiers(body.text)
        if not identifiers:
            raise HTTPException(status_code=400, detail='Pegá al menos una guía, remito o guía agente.')
        if len(identifiers) > 100:
            raise HTTPException(status_code=400, detail='Podés buscar hasta 100 pedidos por vez.')
        response.headers['Cache-Control'] = 'no-store'
        if body.request_id:
            try:
                return label_search_jobs.create(body.request_id, identifiers)
            except ValueError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from None
        try:
            rows = await asyncio.to_thread(label_search_runner, identifiers)
        except Exception:
            logging.getLogger(__name__).exception('Falló búsqueda de etiquetas')
            raise HTTPException(status_code=503, detail='No pude buscar los pedidos en Epresis. Volvé a intentar.') from None
        return {'rows': rows}

    @app.get('/api/etiquetas/buscar/{job_id}')
    async def consultar_busqueda_etiquetas(job_id: uuid.UUID, response: Response,
                                          smartpost_session: str | None = Cookie(default=None, alias=COOKIE_NAME)):
        require_auth(smartpost_session)
        response.headers['Cache-Control'] = 'no-store'
        job = label_search_jobs.get(job_id.hex)
        if job is None:
            raise HTTPException(status_code=404, detail='La búsqueda ya no está disponible. Volvé a buscar los pedidos.')
        return job

    @app.post('/api/etiquetas')
    async def crear_etiquetas_web(body: LabelsBody, smartpost_session: str | None = Cookie(default=None, alias=COOKIE_NAME)):
        require_auth(smartpost_session)
        from app.etiquetas.preparacion import altura_valida, cantidad_etiquetas, preparar_remitos
        required = {
            'remito': 'remito', 'cliente': 'cliente', 'destinatario': 'destinatario',
            'calle': 'calle', 'provincia': 'provincia', 'localidad': 'localidad',
            'codigo_postal': 'código postal',
        }
        total, seen = 0, set()
        for index, item in enumerate(body.pedidos, start=1):
            missing = [label for key, label in required.items() if not str(item.get(key) or '').strip()]
            if missing:
                raise HTTPException(status_code=400, detail=f"Completá {', '.join(missing)} en el pedido {index}.")
            if any(len(str(item.get(key) or '')) > 500 for key in item):
                raise HTTPException(status_code=400, detail='Revisá los datos de los pedidos: hay un campo demasiado largo.')
            try:
                quantity = cantidad_etiquetas(item.get('cantidad'))
                if quantity < 1 or quantity > 100:
                    raise ValueError('Cantidad fuera de rango.')
                labels = preparar_remitos(str(item['remito']), quantity, set())
            except (TypeError, ValueError):
                raise HTTPException(status_code=400, detail='Revisá el remito y la cantidad de etiquetas.') from None
            total += quantity
            if total > 100:
                raise HTTPException(status_code=400, detail='Podés crear hasta 100 etiquetas por lote.')
            if str(item.get('altura') or '').strip() and not altura_valida(item['altura']):
                raise HTTPException(status_code=400, detail='Revisá la altura. Si no la conocés, podés dejarla vacía.')
            for label in labels:
                if label.remito in seen:
                    raise HTTPException(status_code=400, detail=f'El remito {label.remito} está repetido en el lote.')
                seen.add(label.remito)
        try:
            return await asyncio.to_thread(label_manager.create, body.request_id, body.pedidos)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None

    @app.get('/api/etiquetas/{job_id}')
    async def consultar_etiquetas_web(job_id: uuid.UUID, response: Response,
                                     smartpost_session: str | None = Cookie(default=None, alias=COOKIE_NAME)):
        require_auth(smartpost_session)
        job = await asyncio.to_thread(label_manager.get, job_id.hex)
        if not job:
            raise HTTPException(status_code=404, detail='No encontré esta creación de etiquetas.')
        response.headers['Cache-Control'] = 'no-store'
        return job

    @app.get('/api/etiquetas/{job_id}/archivos/{artifact_id}')
    async def etiqueta_png_web(job_id: uuid.UUID, artifact_id: uuid.UUID,
                               smartpost_session: str | None = Cookie(default=None, alias=COOKIE_NAME)):
        require_auth(smartpost_session)
        filename, data = await asyncio.to_thread(label_manager.download, job_id.hex, artifact_id.hex)
        if data is None:
            raise HTTPException(status_code=404, detail='No encontré el PNG de esta etiqueta.')
        return FastAPIResponse(data, media_type='image/png', headers={
            'Cache-Control': 'no-store', 'Content-Disposition': f'attachment; filename="{filename}"',
        })

    @app.post("/api/denuncias/buscar")
    async def buscar_datos_denuncia(body: SearchGuidesBody, response: Response,
                                   smartpost_session: str | None = Cookie(default=None, alias=COOKIE_NAME)) -> dict[str, Any]:
        require_auth(smartpost_session)
        from app.denuncias.input_parser import parse_identifiers
        identifiers = parse_identifiers(body.text)
        if not identifiers:
            raise HTTPException(status_code=400, detail="Pegá al menos una guía, remito o guía agente.")
        if len(identifiers) > 100:
            raise HTTPException(status_code=400, detail="Podés buscar hasta 100 pedidos por vez.")
        try:
            result = await asyncio.to_thread(denuncia_runner, identifiers)
        except Exception:
            raise HTTPException(status_code=503, detail="No pude buscar los datos. Revisá la conexión y la sesión de Epresis e intentá de nuevo.") from None
        response.headers['Cache-Control'] = 'no-store'
        return result

    @app.post("/api/search-guides")
    async def search_guides(body: SearchGuidesBody, smartpost_session: str | None = Cookie(default=None, alias=COOKIE_NAME)) -> dict[str, Any]:
        require_auth(smartpost_session)
        identifiers = extract_search_identifiers(body.text)
        if not identifiers:
            raise HTTPException(status_code=400, detail="Pegá al menos una guía, remito o guía agente.")
        if len(identifiers) > 250:
            raise HTTPException(status_code=400, detail="Máximo 250 identificadores por búsqueda.")
        rows = await asyncio.to_thread(search_runner, identifiers)
        rows = [dict(r) for r in rows]
        from app.web.driver_phone import whatsapp_phone
        for row in rows:
            try:
                row["whatsapp_phone"], row["whatsapp_assumed_mobile"] = whatsapp_phone(row.get("distribuidor_telefono") or "")
            except ValueError:
                row["whatsapp_phone"] = ""
                row["whatsapp_assumed_mobile"] = False
        found = sum(1 for r in rows if not r.get("error"))
        from app.web.incident_store import IncidentStore
        try:
            notices = await asyncio.to_thread(IncidentStore().notices, [r.get("guia") for r in rows])
        except Exception:
            notices = None
        return {
            "notices": notices,
            "count": len(identifiers),
            "found": found,
            "errors": len(rows) - found,
            "rows": rows,
        }

    @app.post("/api/driver-phone")
    async def driver_phone(body: DriverPhoneBody, smartpost_session: str | None = Cookie(default=None, alias=COOKIE_NAME)) -> dict[str, Any]:
        require_auth(smartpost_session)
        from app.web.driver_phone import whatsapp_phone
        try:
            phone, assumed = whatsapp_phone(body.phone)
            return {"phone": phone, "assumed_mobile": assumed}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/preview")
    async def preview(body: PreviewBody, smartpost_session: str | None = Cookie(default=None, alias=COOKIE_NAME)) -> dict[str, Any]:
        require_auth(smartpost_session)
        if int(body.state_id) not in STATE_BY_ID:
            raise HTTPException(status_code=400, detail="Estado inválido")
        try:
            selected_date = operation_date(body.date).isoformat()
        except (ValueError, TypeError):
            raise HTTPException(status_code=400, detail="Fecha inválida. Usá AAAA-MM-DD.")
        identifiers = extract_identifiers(body.text)
        if not identifiers:
            raise HTTPException(status_code=400, detail="Pegá al menos una guía, remito o guía agente.")
        if len(identifiers) > 250:
            raise HTTPException(status_code=400, detail="Máximo 250 identificadores por lote.")
        rows = await asyncio.to_thread(preview_runner, identifiers, int(body.state_id))
        rows = [dict(r) for r in rows]
        for item in rows:
            item["already_assigned"] = item.get("resolution_status") == "resolved" and _same_state(item, int(body.state_id))
        preview_id = uuid.uuid4().hex
        app.state.previews[preview_id] = {
            "created_at": time.time(),
            "identifiers": identifiers,
            "state_id": int(body.state_id),
            "selected_date": selected_date,
            "rows": rows,
        }
        # Purga previews viejas (30 min).
        cutoff = time.time() - 1800
        for key, value in list(app.state.previews.items()):
            if float(value.get("created_at") or 0) < cutoff:
                app.state.previews.pop(key, None)
        return {
            "preview_id": preview_id,
            "state_id": int(body.state_id),
            "state_label": STATE_BY_ID[int(body.state_id)],
            "selected_date": selected_date,
            "count": len(identifiers),
            "rows": rows,
        }

    @app.post("/api/jobs/start")
    async def start_job(body: StartJobBody, smartpost_session: str | None = Cookie(default=None, alias=COOKIE_NAME)) -> dict[str, Any]:
        require_auth(smartpost_session)
        if body.state_id not in STATE_BY_ID:
            raise HTTPException(status_code=400, detail="Estado inválido")
        try:
            selected_date = operation_date(body.date).isoformat()
        except (ValueError, TypeError):
            raise HTTPException(status_code=400, detail="Fecha inválida. Usá AAAA-MM-DD.")
        groups = None
        if body.groups is not None:
            from app.cambio_estado_v2.service import preparar_grupos
            groups = [{'state_id': group.state_id, 'identifiers': extract_identifiers(group.text)} for group in body.groups]
            try:
                identifiers = [value for value, _ in preparar_grupos(groups)]
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc))
        else:
            identifiers = extract_identifiers(body.text)
        if not identifiers:
            raise HTTPException(status_code=400, detail="Pegá al menos una guía, remito o guía agente.")
        if len(identifiers) > 250:
            raise HTTPException(status_code=400, detail="Máximo 250 identificadores por lote.")
        # Persist and enqueue immediately. All Epresis reads and writes happen
        # in the existing server worker, independently of the phone's connection.
        try:
            kwargs = {'selected_date': selected_date, 'request_id': body.request_id.hex}
            if groups is not None:
                kwargs['groups'] = groups
            return await asyncio.to_thread(manager.create_job, identifiers, body.state_id, **kwargs)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc))

    @app.post("/api/jobs")
    async def create_job(body: ConfirmBody, smartpost_session: str | None = Cookie(default=None, alias=COOKIE_NAME)) -> dict[str, Any]:
        require_auth(smartpost_session)
        preview_data = app.state.previews.pop(body.preview_id, None)
        if not preview_data or time.time() - float(preview_data.get("created_at") or 0) > 1800:
            raise HTTPException(status_code=409, detail="La vista previa venció. Volvé a revisar el lote.")
        job = await asyncio.to_thread(manager.create_job, preview_data["identifiers"], int(preview_data["state_id"]), selected_date=preview_data["selected_date"])
        return job

    @app.get("/api/jobs/{job_id}")
    async def get_job(job_id: str, smartpost_session: str | None = Cookie(default=None, alias=COOKIE_NAME)) -> dict[str, Any]:
        require_auth(smartpost_session)
        job = await asyncio.to_thread(manager.get_job, job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Trabajo no encontrado")
        # No exponemos traceback completo al navegador; queda en logs del servidor.
        public = dict(job)
        if public.get("error"):
            public["error"] = "El proceso tuvo un error general. Revisá el log del servidor o reintentá."
        return public

    @app.post("/api/jobs/{job_id}/retry")
    async def retry_job(job_id: str, smartpost_session: str | None = Cookie(default=None, alias=COOKIE_NAME)) -> dict[str, Any]:
        require_auth(smartpost_session)
        try:
            return await asyncio.to_thread(manager.retry_failed, job_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="Trabajo no encontrado")
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc))

    return app


app = create_app()
