"""Adaptador de SmartPost para Baileys."""
import asyncio
import os
import threading
import uuid
from base64 import b64decode
from concurrent.futures import Future
from dataclasses import asdict, replace
from unicodedata import normalize

from app.core.config import resolve_path
from app.delivery.baileys_process import Bridge, BridgeError
from app.delivery.types import DestinoResuelto, EstadoSesion, Grupo, Resultado

TEXT = {
    "BUSY": "WhatsApp está ocupado. Esperá a que termine la operación.",
    "UNLINKED": "Vinculá WhatsApp para seguir.",
    "PAIRING_REQUIRED": "WhatsApp necesita una nueva vinculación. Tocá Vincular WhatsApp y escaneá el QR si aparece.",
    "RECONNECTING": "Se perdió la conexión. SmartPost está intentando recuperarla.",
    "RECONNECT_FAILED": "No pude reconectar. Revisá internet y tocá Vincular WhatsApp.",
    "VERSION_UNSUPPORTED": "WhatsApp rechazó la versión de conexión. Revisá internet y volvé a tocar Vincular WhatsApp.",
    "REPLACED": "La sesión se abrió en otra instancia. Cerrala y volvé a vincular si sigue desconectada.",
    "RESTRICTED": "WhatsApp restringió la sesión. Revisá la cuenta desde el teléfono.",
    "CONTACT_NOT_FOUND": "WhatsApp no encontró ese número. Revisalo y volvé a intentar.",
    "GROUP_AMBIGUOUS": "Hay más de un grupo con ese nombre. Elegí el correcto en Configuración.",
    "GROUP_NOT_FOUND": "El grupo no está disponible en esta cuenta. Revisá la vinculación y el grupo.",
    "GROUP_CHANGED": "El grupo cambió de nombre o de cuenta. Revisá la selección en Configuración.",
    "ENGINE_MISSING": "Falta el componente de Baileys. Reinstalá SmartPost o elegí WhatsApp Web en Configuración.",
    "SEND_UNCONFIRMED": "No pude confirmar el envío. Revisá el chat antes de volver a enviarlo.",
    "ACK_TIMEOUT": "WhatsApp no confirmó el envío a tiempo. Revisá el chat antes de volver a enviar.",
    "CONNECTION_CLOSED": "WhatsApp se desconectó durante el envío. Revisá el chat antes de volver a enviar.",
    "SEND_ERROR": "WhatsApp informó un error durante el envío. Revisá el chat antes de volver a enviar.",
    "ENGINE_ERROR": "WhatsApp no pudo iniciar la operación. Volvé a intentar desde SmartPost. (Código: ENGINE_ERROR)",
    "BRIDGE_CLOSED": "Se interrumpió la conexión con WhatsApp. Volvé a intentar desde SmartPost. (Código: BRIDGE_CLOSED)",
    "BRIDGE_TIMEOUT": "WhatsApp tardó demasiado en responder. Revisá la conexión y volvé a intentar. (Código: BRIDGE_TIMEOUT)",
    "ARCHIVE_WEB_REQUIRED": "Para archivar o desarchivar, SmartPost necesita abrir WhatsApp Web. ¿Querés continuar?",
    "AUTH_STORAGE": "No pude guardar la sesión de WhatsApp. Revisá los permisos de la carpeta de SmartPost.",
    "FILE_INVALID": "El archivo está vacío, no se puede leer o supera los 50 MB.",
    "DESTINATION_EXPIRED": "La sesión cambió. Volvé a revisar el destinatario.",
    "LINK_TIMEOUT": "El QR venció. Tocá Vincular WhatsApp para volver a intentar.",
    "QR_UNAVAILABLE": "WhatsApp no llegó a mostrar el QR. Revisá la conexión de esta PC y volvé a tocar Vincular WhatsApp.",
    "SUBMIT_TIMEOUT": "WhatsApp tardó demasiado en procesar el envío. Revisá el chat antes de volver a enviar.",
    "WRONG_NODE": "La versión de Node o Baileys no coincide con la del instalador.",
    "PILOT_ONLY": "En el piloto sólo podés hacer envíos desde Probar WhatsApp.",
}


def detalle(code):
    import re
    safe_code = code if isinstance(code, str) and re.fullmatch(r'[A-Z_]{1,40}', code) else 'DESCONOCIDO'
    return TEXT.get(code, f"No pude completar la operación de WhatsApp. (Código: {safe_code})")


class WhatsAppError(RuntimeError):
    def __init__(self, code, *, retryable=False):
        super().__init__(detalle(code))
        self.code = code
        self.retryable = retryable


_bridge = None
_bridge_ready = None
_guard = threading.Lock()


def cerrar_puente(expected=None):
    global _bridge, _bridge_ready
    with _guard:
        if expected is not None and _bridge is not expected:
            return
        old, _bridge = _bridge, None
        ready, _bridge_ready = _bridge_ready, None
        if ready is not None and not ready.done():
            ready.set_exception(BridgeError('BRIDGE_CLOSED'))
        if old is not None:
            old.close()


class BaileysEngine:
    name = "baileys"

    def __init__(self, cfg, *, fake=False, executable=None):
        self.cfg = cfg
        self.fake = fake or os.environ.get("SMARTPOST_WA_TEST_ONLY") == "1"
        self.executable = executable

    async def _client(self):
        global _bridge, _bridge_ready
        folder = resolve_path(self.cfg, "whatsapp_baileys_profile")
        with _guard:
            if _bridge is not None and (_bridge.process.poll() is not None or _bridge._reader_closed or
                                       _bridge.session_dir != folder.resolve() or _bridge.fake != self.fake):
                old, _bridge = _bridge, None
                if _bridge_ready is not None and not _bridge_ready.done():
                    _bridge_ready.set_exception(BridgeError('BRIDGE_CLOSED'))
                _bridge_ready = None
                old.close()
            if _bridge is None:
                from app.core.runtime_paths import data_root
                log_dir = resolve_path(self.cfg, 'logs') if self.cfg.get('paths', {}).get('logs') else data_root() / 'runtime/logs'
                _bridge = Bridge(folder, fake=self.fake, executable=self.executable,
                                 diagnostic_path=log_dir / 'whatsapp-session.log')
                _bridge_ready = Future()
                fresh = True
            else:
                fresh = False
            client = _bridge
            ready = _bridge_ready
        if fresh:
            try:
                hello = await client.hello()
                from app.core.runtime_paths import NODE_VERSION
                if hello != {"protocol": 1, "node_version": NODE_VERSION, "baileys_version": "7.2.3"}:
                    raise BridgeError("WRONG_NODE")
                with _guard:
                    if not ready.done():
                        ready.set_result(True)
            except BaseException as exc:
                with _guard:
                    if not ready.done():
                        ready.set_exception(exc if isinstance(exc, Exception) else BridgeError('BRIDGE_CLOSED'))
                    if _bridge is client:
                        _bridge, _bridge_ready = None, None
                        client.close()
                raise
        await asyncio.shield(asyncio.wrap_future(ready))
        return client

    async def _call(self, name, params=None, timeout=30):
        # Sólo repetir consultas sin efectos: un envío puede haber salido aunque
        # el proceso se cierre antes de devolver su respuesta.
        safe_to_retry = name in {"session.status", "groups.list", "destination.resolve"}
        for attempt in range(2):
            client = None
            try:
                client = await self._client()
                return await client.call(name, params, timeout)
            except BridgeError as exc:
                recoverable = exc.code in {"BRIDGE_CLOSED", "BRIDGE_TIMEOUT", "ENGINE_ERROR"}
                if attempt == 0 and safe_to_retry and recoverable:
                    if client is not None:
                        cerrar_puente(client)
                    if name != 'session.status':
                        await self._ready()
                    continue
                if attempt == 0 and name in {'groups.list', 'destination.resolve'} and exc.code == 'RECONNECTING':
                    await self._ready()
                    continue
                raise WhatsAppError(exc.code, retryable=exc.retryable or (safe_to_retry and recoverable)) from None

    async def estado(self):
        return EstadoSesion(**await self._call("session.status"))

    async def _ready(self):
        restarted = False
        deadline = asyncio.get_running_loop().time() + 90
        while asyncio.get_running_loop().time() < deadline:
            state = await self.estado()
            if state.estado == "vinculado":
                return state
            if state.codigo in {"RECONNECT_FAILED", "ENGINE_ERROR"} and not restarted:
                restarted = True
                if state.codigo == "ENGINE_ERROR":
                    cerrar_puente()
                else:
                    await self._call("session.reconnect")
                continue
            if state.estado not in {"conectando", "reconectando"}:
                raise WhatsAppError(state.codigo or "UNLINKED")
            await asyncio.sleep(0.5)
        raise WhatsAppError("RECONNECTING", retryable=True)

    async def vincular(self, *, on_qr=None, on_estado=None, cancel=None, timeout_s=300):
        attempt = uuid.uuid4().hex
        client = None
        saw_qr = False
        try:
            client = await self._client()
            state = EstadoSesion(**await client.call("session.link", {"attempt_id": attempt}))
            loop = asyncio.get_running_loop()
            deadline = loop.time() + timeout_s
            first_qr_deadline = loop.time() + min(95, timeout_s)
            while True:
                if cancel is not None and cancel.is_set():
                    return EstadoSesion(self.name, "sin_vincular")
                if state.estado == "vinculado":
                    return state
                if state.estado in {"bloqueado", "sin_vincular"}:
                    raise WhatsAppError(state.codigo or "UNLINKED")
                if not saw_qr and loop.time() >= first_qr_deadline:
                    raise WhatsAppError("QR_UNAVAILABLE")
                if loop.time() >= deadline:
                    raise WhatsAppError("LINK_TIMEOUT")
                event, qr = client.take_link_events(attempt)
                if event is not None and on_estado:
                    on_estado(event["estado"])
                if qr:
                    saw_qr = True
                    if on_qr:
                        on_qr(b64decode(qr["png_b64"], validate=True))
                await asyncio.sleep(0.25)
                state = EstadoSesion(**await client.call("session.status", timeout=5))
        except BridgeError as exc:
            raise WhatsAppError(exc.code) from None
        finally:
            if client is not None:
                try:
                    await client.call("session.cancel", {"attempt_id": attempt}, timeout=5)
                except BridgeError:
                    cerrar_puente(client)
                client.take_link_events(attempt)

    async def listar_grupos(self):
        await self._ready()
        return tuple(Grupo(**item) for item in (await self._call("groups.list"))["groups"])

    async def resolver_destino(self, destino):
        session = await self._ready()
        saved = (self.cfg.get("whatsapp", {}).get("baileys_groups") or {}).get(destino.rol)
        if destino.tipo == "telefono":
            from app.mensajes_choferes.service import normalize_phone
            destino = replace(destino, valor=normalize_phone(destino.valor))
        if destino.tipo == "grupo" and saved:
            if saved["cuenta"] != session.cuenta:
                raise WhatsAppError("GROUP_CHANGED")
            group = next((item for item in await self.listar_grupos() if item.id_opaco == saved["jid"]), None)
            titles = {normalize("NFC", value).strip() for value in (
                group.titulo if group else "", saved["titulo"], destino.valor,
            )}
            if group is None or len(titles) != 1:
                raise WhatsAppError("GROUP_CHANGED")
            destino = replace(destino, valor=saved["jid"])
        resolved = DestinoResuelto(**await self._call("destination.resolve", asdict(destino)))
        if resolved.cuenta != session.cuenta:
            raise WhatsAppError("DESTINATION_EXPIRED")
        return resolved

    async def _send(self, method, args, id_envio):
        try:
            client = await self._client()
        except (BridgeError, WhatsAppError) as exc:
            return Resultado("not_sent", id_envio, codigo=exc.code, detalle=detalle(exc.code),
                             reintentable=exc.retryable or exc.code in {"BRIDGE_CLOSED", "BRIDGE_TIMEOUT", "ENGINE_ERROR"})
        try:
            raw = await client.call(method, args, timeout=105)
        except BridgeError as exc:
            if exc.stage == "pre_dispatch":
                return Resultado("not_sent", id_envio, codigo=exc.code, detalle=detalle(exc.code),
                                 reintentable=exc.retryable)
            if exc.code in {"BRIDGE_TIMEOUT", "BRIDGE_CLOSED", "ENGINE_ERROR"}:
                cerrar_puente(client)
            return Resultado("unconfirmed", id_envio, codigo="SEND_UNCONFIRMED",
                             detalle=detalle("SEND_UNCONFIRMED") + f" (Conexión: {exc.code})")
        status = raw["estado"]
        code = raw.get("codigo") or "SEND_UNCONFIRMED"
        return Resultado(status, id_envio, raw.get("referencia"),
                         code if status == "unconfirmed" else None,
                         detalle(code) if status == "unconfirmed" else "")

    async def enviar_texto(self, destino, texto, *, id_envio, antes_de_enviar):
        antes_de_enviar()
        args = {"id_opaco": destino.id_opaco, "texto": texto, "id_envio": id_envio}
        result = await self._send("text.send", args, id_envio)
        # Sólo volver a intentar cuando el puente confirmó que no despachó el
        # mensaje. Un resultado incierto nunca se repite automáticamente.
        if result.estado == 'not_sent' and result.reintentable and destino.tipo == 'telefono':
            from app.delivery.types import Destino
            try:
                resolved = await self.resolver_destino(Destino('telefono', destino.etiqueta))
                if resolved.cuenta != destino.cuenta:
                    return Resultado('not_sent', id_envio, codigo='DESTINATION_EXPIRED', detalle=detalle('DESTINATION_EXPIRED'))
                return await self._send('text.send', {**args, 'id_opaco': resolved.id_opaco}, id_envio)
            except (WhatsAppError, ValueError) as exc:
                return Resultado('not_sent', id_envio, detalle=str(exc))
        return result

    async def enviar_archivo(self, destino, ruta, *, nombre, mime, texto, id_envio, antes_de_enviar):
        antes_de_enviar()
        return await self._send("file.send", {
            "id_opaco": destino.id_opaco, "ruta": str(ruta.resolve()), "nombre": nombre,
            "mime": mime, "texto": texto, "id_envio": id_envio,
        }, id_envio)
