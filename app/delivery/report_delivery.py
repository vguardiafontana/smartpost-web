"""Envío de los informes de operación mediante el gateway de WhatsApp."""
import asyncio
from pathlib import Path

from app.core.config import resolve_path, seller_map
from app.delivery.baileys_engine import WhatsAppError
from app.delivery.documents import enviar_documento
from app.delivery.gateway import operacion


async def send_reports(cfg, report_map, state, run, logger, visits_path=None, en_ruta_path=None, filtered_reports=None):
    wa_cfg = cfg.get("whatsapp", {})
    settings = {"whatsapp": wa_cfg, "performance": {"whatsapp": wa_cfg.get("performance", {})}}
    performance = wa_cfg.get("performance", {})
    sellers = seller_map(cfg)
    missing = [seller for seller in report_map if not sellers.get(seller, {}).get("whatsapp_group", "").strip()]
    if missing:
        raise RuntimeError("Faltan grupos de WhatsApp en config.yaml para: " + ", ".join(sorted(missing)))
    visits = cfg.get("visitas", {})
    visits_group = str(visits.get("whatsapp_group") or "").strip()
    if (visits_path is not None or en_ruta_path is not None) and not visits_group:
        raise RuntimeError("Falta configurar el grupo de WhatsApp para VISITAS.")
    caption = wa_cfg.get("attachment_caption", "Buenas noches, adjunto el reporte del día {date}.")
    jobs = [(seller, path, sellers[seller]["whatsapp_group"].strip(), f"reportes:seller:{seller}", caption)
            for seller, path in report_map.items()]
    visits_caption = str(visits.get("whatsapp_message") or "")
    trailing = [(name, path, visits_group, "visitas", visits_caption) for name, path in
                (("VISITAS", visits_path), ("SAMEDAY EN RUTA", en_ruta_path)) if path is not None]
    for report in filtered_reports or []:
        if not str(report.get('group') or '').strip():
            raise RuntimeError(f"Falta el grupo de WhatsApp para {report['name']}.")
        trailing.append((report['name'], report['path'], report['group'], 'reportes:filtro:' + report['id'], ''))
    auto_send = bool(wa_cfg.get("auto_send", True)) and not run.dry_run
    screenshots = resolve_path(cfg, "logs") / "whatsapp_screens"
    between = max(0, int(performance.get("between_sends_ms", 350))) / 1000
    results = {}
    pending = []
    session_failure = None

    # El usuario inició explícitamente el envío de reportes desde la aplicación.
    async with operacion(cfg, dry_run=not auto_send, prueba=True) as operation:
        async with operation.lote() as wa:
            async def attempt(job, round_number):
                nonlocal session_failure
                seller, path, group, role, template = job
                base = {"seller": seller, "group": group, "file": Path(path).name}
                if session_failure:
                    results[seller] = {**base, "status": "pending_retry", "reason": session_failure}
                    return
                try:
                    result = await enviar_documento(wa, path, seller, group, role, auto_send,
                                                     screenshots, settings, state, run, template)
                    results[seller] = {**result, **({"retried": True} if round_number == 2 else {})}
                    logger.info("[WHATSAPP] %s: %s", seller, result["status"])
                except Exception as exc:
                    code = getattr(exc, "code", None)
                    if code in {"UNLINKED", "PAIRING_REQUIRED", "REPLACED", "RESTRICTED", "ENGINE_MISSING",
                                "AUTH_STORAGE", "PILOT_ONLY", "VERSION_UNSUPPORTED", "WRONG_NODE"}:
                        session_failure = str(exc)
                    can_retry = exc.retryable if isinstance(exc, WhatsAppError) else wa.motor == "playwright"
                    retry = round_number == 1 and can_retry and not session_failure
                    results[seller] = {**base, "status": "pending_retry" if retry else "error",
                                       "reason": str(exc), "attempt_round": round_number}
                    if retry:
                        pending.append(job)
                    try:
                        await wa.limpiar_busqueda()
                    except Exception:
                        pass
                if wa.motor == "playwright" and between:
                    await asyncio.sleep(between)

            for job in jobs:
                await attempt(job, 1)
            if pending:
                await asyncio.sleep(max(1800, int(performance.get("pending_retry_pause_ms", 1800))) / 1000)
                for job in pending:
                    await attempt(job, 2)
            for job in trailing:
                pending.clear()
                await attempt(job, 1)
                if pending:
                    await asyncio.sleep(max(1800, int(performance.get("pending_retry_pause_ms", 1800))) / 1000)
                    await attempt(job, 2)
                if auto_send and results[job[0]]["status"] == "sent" and wa.motor == "playwright":
                    await asyncio.sleep(max(0, int(performance.get("final_visitas_close_delay_ms", 5000))) / 1000)

    order = [job[0] for job in jobs] + ["SAMEDAY EN RUTA", "VISITAS"] + [r['name'] for r in (filtered_reports or [])]
    return [results[name] for name in order if name in results]
