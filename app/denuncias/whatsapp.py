from __future__ import annotations

import asyncio
from pathlib import Path

from app.core.config import resolve_path, seller_map
from app.core.models import RunContext
from app.core.state import StateDB
from app.delivery.documents import enviar_documento
from app.delivery.gateway import operacion
from app.denuncias.messages import seller_message
import re
import unicodedata


async def send_denuncia_pdf(pdf_path: Path, grouped_remitos: dict[str, list[str]], cfg: dict, state: StateDB, run: RunContext, logger):
    dcfg = cfg.get("denuncias") or {}
    wa_cfg = cfg.get("whatsapp") or {}
    general_group = str(dcfg.get("whatsapp_group", "CONSULTAS / Operación nocturna")).strip()
    if not general_group:
        raise RuntimeError("Falta el grupo general de WhatsApp para Denuncias.")
    sellers = seller_map(cfg)
    def norm_name(value: str) -> str:
        t = unicodedata.normalize("NFKD", str(value or ""))
        t = "".join(ch for ch in t if not unicodedata.combining(ch))
        return re.sub(r"[^A-Z0-9]+", " ", t.upper()).strip()
    custom_groups = {}
    for item in dcfg.get("seller_groups") or []:
        name = str(item.get("seller", "")).strip()
        group = str(item.get("whatsapp_group", "")).strip()
        if name and group:
            custom_groups[norm_name(name)] = group
    singular = str(dcfg.get("seller_message_singular", "Buenas noches, lamentamos informar que el siguiente envío, remito {remito}, se encuentra en estado siniestrado. Adjuntamos la denuncia correspondiente."))
    plural = str(dcfg.get("seller_message_plural", "Buenas noches, lamentamos informar que los siguientes envíos se encuentran en estado siniestrado:\n\n{remitos}\n\nAdjuntamos la denuncia correspondiente."))
    settings = {
        "whatsapp": {"browser": wa_cfg.get("browser", "chromium"), "attachment_caption": ""},
        "performance": {"whatsapp": wa_cfg.get("performance", {})},
    }
    screenshots = resolve_path(cfg, "logs") / "whatsapp_screens"
    auto_send = bool(wa_cfg.get("auto_send", True)) and not run.dry_run
    results = []

    # La opción de enviar la denuncia fue elegida expresamente en la pantalla.
    async with operacion(cfg, dry_run=not auto_send, prueba=True) as operation:
        async with operation.lote() as wa:
            jobs = [("DENUNCIA", general_group, "denuncias:general", "")]
            for seller, remitos in grouped_remitos.items():
                group = custom_groups.get(norm_name(seller)) or str(
                    (sellers.get(seller) or {}).get("whatsapp_group", "")
                ).strip()
                if not group:
                    raise RuntimeError(
                        f"Falta el grupo de WhatsApp del seller {seller}. "
                        "Configurá ese seller en Configuración → Denuncias → Grupos adicionales."
                    )
                jobs.append((f"DENUNCIA {seller}", group, f"denuncias:seller:{seller}",
                             seller_message(remitos, singular, plural)))
            for seller, group, role, template in jobs:
                result = await enviar_documento(wa, pdf_path, seller, group, role, auto_send, screenshots,
                                                 settings, state, run, template)
                results.append(result)
                logger.info("[DENUNCIAS][WHATSAPP] %s: %s", seller, result["status"])
                if result["status"] in {"unconfirmed", "not_sent"}:
                    break
                if wa.motor == "playwright":
                    await asyncio.sleep(max(0, int(wa_cfg.get("performance", {}).get("between_sends_ms", 150))) / 1000)
    return results
