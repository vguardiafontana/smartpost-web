"""Consulta de distribuidores en el padrón de Epresis."""
import json
import logging
import re

from playwright.async_api import async_playwright
from app.core.runtime_paths import chromium_options
from app.core.config import epresis_settings, resolve_path
from app.descarga.auth import ensure_authenticated, extract_csrf_token
from app.busqueda_guias.service import (distributor_data_url, _extract_distributor_rows, _extract_distributor_phone, _first,
                                         _download_distributor_excel_index, _related_distributor_rows)
from app.busqueda_guias.distributor_profiles import related_phones
from app.mensajes_choferes.telefonos import opciones_telefono, primer_valido


async def buscar_distribuidores(cfg, consulta):
    query = consulta.strip()
    if not query:
        return []
    settings = epresis_settings(cfg)
    path = str((cfg.get('busqueda_guias') or {}).get('distributor_search_path') or
               (cfg.get('denuncias') or {}).get('distributor_search_path') or '/distribuidores/lista-distribuidores')
    url = settings['base_url'].rstrip('/') + path
    logger = logging.getLogger('smartpost.distribuidores')
    async with async_playwright() as p:
        profile = resolve_path(cfg, 'epresis_profile')
        profile.mkdir(parents=True, exist_ok=True)
        context = await p.chromium.launch_persistent_context(**chromium_options(), user_data_dir=str(profile),
            headless=bool(settings.get('headless', True)), accept_downloads=True)
        try:
            page = context.pages[0] if context.pages else await context.new_page()
            await ensure_authenticated(page, settings, logger)
            response = await page.goto(url, wait_until='domcontentloaded', timeout=settings['request_timeout_ms'])
            if response and response.status >= 400:
                raise RuntimeError('No pude abrir el padrón de distribuidores en Epresis.')
            csrf = await extract_csrf_token(page)
            field = 'dni' if re.fullmatch(r'[\d.\s]+[PA]?', query, re.I) else 'apellido'
            terms = [re.sub(r'\D', '', query)] if field == 'dni' else list(dict.fromkeys(
                word.strip(',') for word in query.split() if word.strip(',')))
            results = []
            seen = set()
            api_error = None
            for term in terms:
                response = await context.request.post(distributor_data_url(settings['base_url']), form={'order': 'asc', 'limit': '50', 'offset': '0', '_token': csrf,
                    'estado': '1', 'filter': json.dumps({field: term}, ensure_ascii=False)},
                    headers={'Accept': 'application/json', 'X-Requested-With': 'XMLHttpRequest', 'Referer': url},
                    timeout=int(settings.get('request_timeout_ms', 30000)))
                if not response.ok:
                    api_error = response.status
                    break
                try:
                    data = await response.json()
                except Exception:
                    data = await response.text()
                for row in _extract_distributor_rows(data):
                    name = ' '.join(str(row.get(k) or '').strip() for k in ('nombre', 'apellido')).strip()
                    dni = _first(row.get('dni'), row.get('documento'), row.get('codigo'))
                    phone = primer_valido(row.get('celular'), row.get('telefono'), _extract_distributor_phone(row))
                    key = (name, dni, phone)
                    if (name or dni) and key not in seen:
                        seen.add(key)
                        results.append({'name': name or 'Distribuidor', 'dni': dni, 'phone': phone,
                            'phone_options': opciones_telefono(row.get('telefono'), row.get('celular'), 'grilla de Epresis', phone)})
            if api_error or not results or any(not item['phone'] for item in results):
                directory = await _download_distributor_excel_index(page, context, settings, logger)
                if api_error or not results:
                    if api_error and not directory:
                        raise RuntimeError(f'No pude consultar el padrón de Epresis (HTTP {api_error}) ni descargar su lista de distribuidores.')
                    tokens = [word.casefold().strip(',') for word in query.split() if word.strip(',')]
                    query_dni = re.sub(r'\D', '', query)
                    entries = ((row["dni"], row) for row in directory.records) if hasattr(directory, "records") else directory.items()
                    for dni, item in entries:
                        name = item.get('name', '').strip()
                        matches = (query_dni in dni if field == 'dni' else
                                   all(token in name.casefold() for token in tokens))
                        if matches:
                            results.append({'name': name or 'Distribuidor', 'dni': dni,
                                            'phone': item.get('phone', ''),
                                            'phone_options': opciones_telefono(item.get('telefono'), item.get('celular'), 'padrón de Epresis', item.get('phone'))})
                for item in results:
                    dni = re.sub(r'\D', '', item['dni'])
                    match = directory.get(dni) if dni else None
                    if not item['phone'] and match and not match.get('ambiguous'):
                        item['phone'] = match.get('phone', '')
                        item['phone_options'] = opciones_telefono(match.get('telefono'), match.get('celular'), 'padrón de Epresis', item['phone'])
                for item in results:
                    if item['phone']:
                        continue
                    dni = re.sub(r'\D', '', item['dni'])
                    candidates = related_phones(dni, item['name'], [*results, *getattr(directory, 'records', [])])
                    if not candidates and not api_error:
                        other = await _related_distributor_rows(context, settings, csrf, dni, item['name'], logger)
                        candidates = related_phones(dni, item['name'], other)
                    if candidates:
                        item['phone_options'] = [{'numero': value['numero'], 'origen': value['origen']} for value in candidates]
                        item['phone'] = candidates[0]['numero'] if len(candidates) == 1 else ''
            return results
        finally:
            await context.close()
