"""Asistentes de WhatsApp disponibles en Configuración."""
import uuid
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtWidgets import QFileDialog, QInputDialog, QLineEdit, QMessageBox

from app.core.config import resolve_path, seller_map
from app.core.state import StateDB
from app.delivery.documents import enviar_documento
from app.delivery.gateway import esperar_turno, operacion, recordar_despacho
from app.delivery.types import Destino
from app.gui.whatsapp_link_dialog import WhatsAppOperationDialog
from app.mensajes_choferes.service import normalize_phone


def execute(parent, task):
    dialog = WhatsAppOperationDialog(task, "WhatsApp", "Esperá a que termine la operación.", parent)
    result, error = dialog.run()
    if error:
        QMessageBox.warning(parent, "WhatsApp", error)
    return result


async def _groups(cfg, worker):
    async with operacion(cfg, motor="baileys") as wa:
        session = await wa.estado()
        groups = await wa.listar_grupos()
        session = await wa.estado()
        return session.cuenta, groups


def bind_group(parent, cfg):
    sellers = seller_map(cfg)
    dcfg = cfg.get("denuncias", {})
    roles = {"visitas": cfg.get("visitas", {}).get("whatsapp_group"),
             "denuncias:general": dcfg.get("whatsapp_group")}
    for hour, field in getattr(parent, "night_groups", {}).items():
        roles[f"nocturnos:{hour}"] = field.text().strip()
    for seller, data in sellers.items():
        roles[f"reportes:seller:{seller}"] = data.get("whatsapp_group")
        roles[f"denuncias:seller:{seller}"] = data.get("whatsapp_group")
    for item in dcfg.get("seller_groups") or []:
        roles[f"denuncias:seller:{item['seller']}"] = item.get("whatsapp_group")
    options = {f"{role} · {group}": (role, group) for role, group in roles.items() if group}
    if not options:
        QMessageBox.information(parent, "Grupos de WhatsApp", "Primero guardá un nombre de grupo en Configuración.")
        return
    selected, ok = QInputDialog.getItem(parent, "Grupos de WhatsApp", "Elegí el destino de SmartPost",
                                        list(options), 0, False)
    if not ok:
        return
    role, expected = options[selected]
    snapshot = execute(parent, lambda worker: _groups(cfg, worker))
    if snapshot is None:
        return
    account, groups = snapshot
    from unicodedata import normalize

    candidates = {f"{group.titulo} · ID {group.id_opaco.removesuffix('@g.us')[-8:]}": group
                  for group in groups if normalize("NFC", group.titulo).strip() == normalize("NFC", expected).strip()}
    if not candidates:
        QMessageBox.warning(parent, "Grupos de WhatsApp", "No encontré un grupo con ese título en la cuenta vinculada.")
        return
    choice, ok = QInputDialog.getItem(parent, "Vincular grupo", "Verificá el ID y elegí el grupo",
                                      list(candidates), 0, False)
    if ok:
        group = candidates[choice]
        cfg["whatsapp"].setdefault("baileys_groups", {})[role] = {
            "cuenta": account, "jid": group.id_opaco, "titulo": group.titulo,
        }
        QMessageBox.information(parent, "Grupos de WhatsApp", "Tocá Guardar para aplicar la selección.")


def review_files(parent, cfg):
    db = StateDB(resolve_path(cfg, "state_db"))
    try:
        rows = db.pending_file_attempts()
        if not rows:
            QMessageBox.information(parent, "Envíos sin confirmar", "No hay adjuntos para revisar.")
            return
        labels = {f"{row['nombre']} · {row['grupo']} · {row['id_envio'][:8]}": row for row in rows}
        choice, ok = QInputDialog.getItem(parent, "Envíos sin confirmar", "Elegí un envío",
                                          list(labels), 0, False)
        if not ok:
            return
        statuses = {"Sigue sin confirmar": None, "Encontré el archivo en el chat": "sent",
                    "Verifiqué que no se envió": "not_sent"}
        choice_status, ok = QInputDialog.getItem(parent, "Resultado de la revisión", "¿Qué viste en el chat?",
                                                 list(statuses), 0, False)
        if ok and statuses[choice_status]:
            db.finish_file_attempt(labels[choice]["id_envio"], statuses[choice_status])
    finally:
        db.close()


def test_delivery(parent, cfg, motor):
    choices = ["Mi propio número"] if motor == "playwright" else ["Mi propio número", "Un grupo de prueba"]
    mode, ok = QInputDialog.getItem(parent, "Probar WhatsApp", "Elegí a quién enviar la prueba", choices, 0, False)
    if not ok:
        return
    cfg = deepcopy(cfg)
    route = Destino("propio", "")
    file = None
    group = None
    if mode == "Un grupo de prueba":
        snapshot = execute(parent, lambda worker: _groups(cfg, worker))
        if snapshot is None:
            return
        account, groups = snapshot
        group_options = {f"{item.titulo} · {item.id_opaco.removesuffix('@g.us')[-8:]}": item for item in groups}
        if not group_options:
            QMessageBox.information(parent, "Probar WhatsApp", "La cuenta no tiene grupos para elegir.")
            return
        choice, ok = QInputDialog.getItem(parent, "Grupo de prueba", "Elegí el grupo de prueba",
                                          list(group_options), 0, False)
        if not ok:
            return
        group = group_options[choice]
        picked, _ = QFileDialog.getOpenFileName(parent, "Elegí un archivo de prueba", "",
                                              "Documentos (*.pdf *.xlsx *.xls)")
        if not picked:
            return
        file = Path(picked)
        cfg["whatsapp"].setdefault("baileys_groups", {})["prueba"] = {
            "cuenta": account, "jid": group.id_opaco, "titulo": group.titulo,
        }
    elif motor == "playwright":
        value, ok = QInputDialog.getText(parent, "Tu número", "Ingresá únicamente tu propio celular")
        if not ok:
            return
        try:
            route = Destino("telefono", normalize_phone(value))
        except ValueError as exc:
            QMessageBox.warning(parent, "Tu número", str(exc))
            return
    message, ok = QInputDialog.getText(parent, "Mensaje de prueba",
                                      "Texto" if file is None else "Leyenda (opcional)", QLineEdit.Normal,
                                      "Prueba SmartPost" if file is None else "")
    if not ok or (file is None and not message.strip()):
        return
    target = (f"{group.titulo} · {file.name}" if file else
              route.valor if motor == "playwright" else "Mi propio número")
    if QMessageBox.question(parent, "Enviar prueba", f"¿Querés enviar la prueba a {target}?") != QMessageBox.Yes:
        return

    async def task(worker):
        from time import time
        from app.core.dates import business_now

        db = StateDB(resolve_path(cfg, "state_db"))
        try:
            async with operacion(cfg, motor=motor, prueba=True) as op:
                async with op.lote() as wa:
                    if file:
                        date = business_now()
                        run = SimpleNamespace(message_date=date.strftime("%d/%m"), date_ddmmyyyy=date.strftime("%d/%m/%Y"))
                        return await enviar_documento(
                            wa, file, "PRUEBA", group.titulo, "prueba", True, Path(),
                            {}, db, run, message.replace("{", "{{").replace("}", "}}"),
                        )
                    dest = await wa.resolver_destino(route)
                    db.recover_driver_messages()
                    key = route.valor or "propio:" + dest.cuenta
                    if db.conn.execute("SELECT 1 FROM driver_messages WHERE phone=? AND body=? AND "
                                       "status IN ('sending','unconfirmed')", (key, message)).fetchone():
                        return {"status": "unconfirmed", "reason": "Revisá el envío anterior en el historial."}
                    send_id = uuid.uuid4().hex
                    db.create_driver_message({"id": send_id, "chofer": "Prueba SmartPost", "telefono": key,
                                              "guias": [], "texto": message}, uuid.uuid4().hex, dest.cuenta)
                    if motor == "baileys":
                        await esperar_turno(cfg, db)
                    def register():
                        db.begin_driver_attempt(send_id, motor, time() if motor == "baileys" else None)
                        if motor == "baileys":
                            recordar_despacho(db)
                    result = await wa.enviar_texto(dest, message, id_envio=send_id, antes_de_enviar=register)
                    db.finish_driver_attempt(send_id, result.estado, result.detalle, result.referencia)
                    return {"status": result.estado, "reason": result.detalle}
        finally:
            db.close()

    result = execute(parent, task)
    if result:
        labels = {"sent": "Enviado.", "not_sent": "No enviado.", "unconfirmed": "Sin confirmar.",
                  "already_sent": "Ya estaba enviado."}
        QMessageBox.information(parent, "Prueba de WhatsApp",
                                f"{labels.get(result['status'], 'Operación terminada.')} {result.get('reason', '')}")
