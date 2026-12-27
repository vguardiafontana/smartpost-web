"""Registro y despacho de documentos de SmartPost."""
import time
import uuid
from pathlib import Path

from app.core.state import RecentDispatch
from app.core.utils import sha256_file
from app.delivery.baileys_engine import WhatsAppError, detalle
from app.delivery.gateway import esperar_turno, recordar_despacho
from app.delivery.types import Destino

MIME = {
    ".pdf": "application/pdf",
    ".xls": "application/vnd.ms-excel",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
}


async def enviar_documento(wa, path, seller, group, role, auto_send, screenshots, settings, state, run, template):
    path = Path(path)
    if wa.motor == "playwright":
        return await wa.documento_legacy(
            path, seller, group, auto_send, screenshots, settings, state, run, template
        )
    base = {"seller": seller, "group": group, "file": path.name}
    mime = MIME.get(path.suffix.lower())
    if not mime or not path.is_file() or not 0 < path.stat().st_size <= 50 * 1024 * 1024:
        raise WhatsAppError("FILE_INVALID")
    sha = sha256_file(path)
    if state.already_sent(sha, group):
        return {**base, "status": "already_sent"}
    if state.pending_confirmation(sha, group):
        return {**base, "status": "unconfirmed", "reason": detalle("SEND_UNCONFIRMED")}
    text = template.format(date=run.message_date)
    if not auto_send:
        return {**base, "status": "preview_only", "message": text}
    dest = await wa.resolver_destino(Destino("grupo", group, role))
    existing = state.find_file_attempt(sha, dest.cuenta, dest.id_opaco)
    if existing == "sent":
        return {**base, "status": "already_sent"}
    if existing:
        return {**base, "status": "unconfirmed", "reason": detalle("SEND_UNCONFIRMED")}
    await esperar_turno(wa.cfg, state)
    send_id = uuid.uuid4().hex
    registered = False

    def register():
        nonlocal registered
        state.begin_file_attempt(send_id, sha, group, path.name, seller,
                                 run.date_ddmmyyyy, dest, time.time())
        registered = True
        recordar_despacho(state)

    try:
        result = await wa.enviar_archivo(
            dest, path, nombre=path.name, mime=mime, texto=text, id_envio=send_id, antes_de_enviar=register,
        )
    except RecentDispatch as prior:
        if prior.args[0] == "sent":
            return {**base, "status": "already_sent"}
        return {**base, "status": "unconfirmed", "reason": "Ya hay un envío reciente. Revisá el grupo antes de repetir."}
    except Exception:
        if not registered:
            raise
        state.finish_file_attempt(send_id, "unconfirmed")
        return {**base, "status": "unconfirmed", "reason": detalle("SEND_UNCONFIRMED")}
    if registered:
        state.finish_file_attempt(send_id, result.estado, result.referencia)
    if result.estado == "not_sent" and result.reintentable:
        raise WhatsAppError(result.codigo, retryable=True)
    return {**base, "status": result.estado, "reason": result.detalle, "message": text}
