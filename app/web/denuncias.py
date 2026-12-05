"""Preparación de datos para completar denuncias manualmente desde la web."""
import asyncio
import logging
import re
from dataclasses import asdict

from app.core.dates import business_now
from app.denuncias.history import messages_for_shipments
from app.denuncias.narratives import ShipmentLine, generate_unknown_circumstances
from app.denuncias.service import apply_saved_driver_profile, resolve_shipments_and_driver


def buscar_denuncia(cfg, identifiers, operation_lock):
    logger = logging.Logger('smartpost.web.denuncias')
    logger.addHandler(logging.NullHandler())
    with operation_lock:
        shipments, driver = asyncio.run(resolve_shipments_and_driver(
            cfg, [{'query': identifier, 'seller': ''} for identifier in identifiers], logger))
    driver = apply_saved_driver_profile(cfg, driver)
    rows = [item.to_dict() for item in shipments]
    resolved = [item for item in rows if item.get('guia') and item.get('seller') and item.get('remito')]
    first = rows[0] if rows else {}
    address = str(first.get('address') or '').strip()
    match = re.match(r'^(.*?)[,\s]+(\d+[A-Za-z]?)$', address)
    locality = str(first.get('locality') or '').strip()
    incident = {'date': business_now().strftime('%d/%m/%Y'),
                'time': str((cfg.get('denuncias') or {}).get('default_time', '21:00')),
                'partido': locality, 'locality': locality,
                'street': match.group(1).strip() if match else address,
                'number': match.group(2) if match else '', 'corner': '', 'location_detail': '',
                'violence': 'Sí'}
    lines = [ShipmentLine(str(item['seller']), str(item['remito']), str(item.get('sale_number') or ''))
             for item in resolved]
    return {'shipments': rows, 'driver': asdict(driver), 'incident': incident,
            'narrative': generate_unknown_circumstances(lines) if lines else '',
            'messages': messages_for_shipments(resolved, cfg),
            'unresolved': [str(item.get('query') or '') for item in rows
                           if not (item.get('guia') and item.get('seller') and item.get('remito'))]}
