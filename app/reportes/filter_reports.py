"""Configuración de reportes globales por estado y servicio."""
from copy import deepcopy
from uuid import uuid4

from app.cambio_estado.states import STATE_BY_ID
from app.procesamiento.rules import normalize_key

SERVICES = ('', 'SAMEDAY', 'FLEX', 'EXPRESS', 'STANDARD', 'PRIORITY', 'ECONOMY')


def defaults(cfg):
    enabled = bool((cfg.get('visitas') or {}).get('enabled', True))
    return {'visitas': enabled, 'sameday': enabled, 'custom': []}


def validate(options, cfg, *, require_group=False):
    if not isinstance(options, dict) or not isinstance(options.get('visitas'), bool) or not isinstance(options.get('sameday'), bool):
        raise ValueError('Revisá las opciones de VISITAS y SAMEDAY.')
    items = options.get('custom', [])
    if not isinstance(items, list) or len(items) > 30:
        raise ValueError('Podés configurar hasta 30 reportes por filtro.')
    reserved = {normalize_key(x) for x in ('VISITAS', 'SAMEDAY EN RUTA', 'TODOS')}
    reserved.update(normalize_key(s.get('seller', '')) for s in cfg.get('sellers', []))
    result, ids = [], set()
    for entry in items:
        name = str(entry.get('name') or '').strip()
        if not name or len(name) > 70 or any(c in name for c in '/\\:*?"<>|{}') or any(ord(c) < 32 for c in name):
            raise ValueError('Ingresá un nombre válido para cada reporte.')
        key = normalize_key(name)
        if not key or key in reserved:
            raise ValueError(f'El nombre {name} ya está en uso.')
        reserved.add(key)
        try:
            states = sorted(set(int(x) for x in entry.get('states', [])))
        except (TypeError, ValueError):
            raise ValueError('Elegí estados válidos para el reporte.') from None
        if not states or any(state not in STATE_BY_ID for state in states):
            raise ValueError('Elegí al menos un estado válido para cada reporte.')
        service = str(entry.get('service') or '').strip().upper()
        if service not in SERVICES:
            raise ValueError('Elegí un servicio válido.')
        group = str(entry.get('group') or '').strip()
        if require_group and entry.get('enabled', True) and not group:
            raise ValueError(f'Completá el grupo de WhatsApp de {name}.')
        ident = str(entry.get('id') or uuid4().hex)
        try:
            from uuid import UUID
            ident = UUID(ident).hex
        except ValueError:
            raise ValueError('Identificador de reporte inválido.') from None
        if ident in ids:
            raise ValueError('Hay un reporte duplicado.')
        ids.add(ident)
        result.append({'id': ident, 'name': name, 'states': states, 'service': service,
                       'group': group, 'enabled': bool(entry.get('enabled', True))})
    return {'visitas': options['visitas'], 'sameday': options['sameday'], 'custom': result}


def desktop_options(cfg):
    return deepcopy(cfg.get('reportes_por_filtro') or defaults(cfg))


def report_run_config(cfg, sameday_only=False):
    """Elegir los reportes del lote sin modificar las opciones guardadas."""
    options = desktop_options(cfg)
    if sameday_only:
        return {**cfg, 'sellers': [], 'reportes_por_filtro': {
            'visitas': False, 'sameday': True, 'custom': []}, '_sameday_only': True}
    options['sameday'] = False
    return {**cfg, 'reportes_por_filtro': options}


def save_desktop(options):
    from app.core.config import load_config, save_config
    from app.reportes.desktop_sellers import apply_desktop_sellers
    cfg = load_config()
    cfg['reportes_por_filtro'] = validate(options, apply_desktop_sellers(cfg), require_group=True)
    cfg.setdefault('visitas', {})['enabled'] = cfg['reportes_por_filtro']['visitas']
    save_config(cfg)
