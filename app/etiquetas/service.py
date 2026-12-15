"""Creación de guías y captura de etiquetas en Epresis."""
from __future__ import annotations

import asyncio
import html
import json
import logging
import math
import re
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from app.core.runtime_paths import chromium_options
from app.etiquetas.preparacion import observaciones_para_etiqueta, preparar_remitos
from app.etiquetas.resultado import GuardadoSinConfirmar, guia_guardada


class ErrorEtiqueta(RuntimeError):
    pass


def url_etiqueta(base, guia):
    if not str(guia).isdigit():
        raise ValueError('El número de guía es inválido.')
    return base.rstrip('/') + '/guias/remito/imprimir-guia?' + urlencode(
        {'url': 'ETIQUETA_100X150_SIMPLE_HTML', 'guia_id': str(guia)})


def url_etiquetas(base, guias):
    values = [str(value) for value in guias]
    if not values or any(not value.isdigit() or int(value) <= 0 for value in values):
        raise ValueError('Los números de guía son inválidos.')
    return base.rstrip('/') + '/guias/remito/imprimir-guia?' + urlencode(
        {'url': 'ETIQUETA_FLEX_19x10', 'guia_id': ','.join(values)}, safe=',')


async def _json(response, accion):
    if not response.ok:
        detail = ''
        try:
            data = await response.json()
            if isinstance(data, dict):
                raw = data.get('errors') or data.get('message') or data.get('text')
                if isinstance(raw, str):
                    detail = raw[:400]
                elif isinstance(raw, dict):
                    detail = '; '.join(f"{k}: {', '.join(map(str, v)) if isinstance(v, list) else v}" for k, v in raw.items())[:400]
        except Exception:
            pass
        raise ErrorEtiqueta(f'{accion}: Epresis respondió HTTP {response.status}.' + (f' {detail}' if detail else ''))
    try:
        return await response.json()
    except Exception as exc:
        raise ErrorEtiqueta(f'{accion}: Epresis devolvió una respuesta inesperada.') from exc


async def _solicitar(context, base, path, form, referer, accion, timeout):
    response = await context.request.post(base + path, form=form,
        headers={'Accept': 'application/json', 'X-Requested-With': 'XMLHttpRequest', 'Referer': referer}, timeout=timeout)
    return await _json(response, accion)


async def remito_existe(api, remito, *, devolver_guia=False):
    from app.descarga.epresis_api import FILTER_FIELDS
    from app.cambio_estado.service import _find_rows, _get_nested
    form = {key: '' for key in FILTER_FIELDS}
    form.update({'_token': api.csrf, 'rto_cliente': remito, 'sort': 'id', 'order': 'desc', 'limit': '100', 'offset': '0'})
    response = await api.request.post(api._url(api.settings['filter_path']), form=form,
        headers={'Accept': 'application/json', 'X-Requested-With': 'XMLHttpRequest', 'Referer': api.referer},
        timeout=api.settings['request_timeout_ms'])
    data = await api._json_response(response, 'verificar remito existente')

    def numero_remito(row):
        value = str(row.get('remito') or row.get('rto_cliente') or
                    _get_nested(row, ('datos_envios', 'rto_cliente'), ('dato_flex', 'shipping_id')) or '')
        return html.unescape(re.sub(r'</?a\b[^>]*>', '', value, flags=re.I)).strip()

    def inspect(payload):
        rows = _find_rows(payload)
        raw_rows = payload if isinstance(payload, list) else None
        if isinstance(payload, dict):
            raw_rows = next((payload[key] for key in ('rows', 'data', 'results', 'items', 'records', 'guias')
                             if isinstance(payload.get(key), list)), None)
            if raw_rows is None and rows == [payload]:
                raw_rows = rows
        if not isinstance(raw_rows, list) or any(not isinstance(row, dict) for row in raw_rows):
            return None
        values = [numero_remito(row) for row in rows]
        if remito in values:
            if not devolver_guia:
                return True
            ids = {str(row.get('id') or row.get('retiro_id') or '').strip()
                   for row, value in zip(rows, values) if value == remito}
            ids.discard('')
            if len(ids) > 1:
                raise ErrorEtiqueta(f'Epresis devolvió más de una guía para el remito {remito}.')
            if not ids:
                return None
            guide = ids.pop()
            return guide if re.fullmatch(r'[0-9]+', guide) and int(guide) > 0 else None
        total = payload.get('total') if isinstance(payload, dict) else None
        if (any(not value or '<' in value or '>' in value for value in values) or len(rows) >= 100 or
                (isinstance(payload, dict) and payload.get('has_more') is True) or
                (isinstance(total, (int, str)) and str(total).isdigit() and int(total) > len(rows))):
            return None
        return False
    result = inspect(data)
    if result is not None:
        return result
    # La grilla puede omitir el remito o paginar resultados. El buscador de
    # remitos es independiente y devuelve la guía original con ese campo.
    response = await api.request.post(api._url('/tracker/searchByRemitoCliente'),
        form={'id': remito, '_token': api.csrf},
        headers={'Accept': 'application/json', 'X-Requested-With': 'XMLHttpRequest', 'Referer': api.referer},
        timeout=api.settings['request_timeout_ms'])
    result = inspect(await api._json_response(response, 'buscar remito existente'))
    # Una respuesta sin resultados no invalida una coincidencia ya observada.
    if result is None or (result is False and any(numero_remito(row) == remito for row in _find_rows(data))):
        raise ErrorEtiqueta(f'No pude verificar si ya existe {remito}. Revisalo en Epresis antes de crear la etiqueta.')
    return result


async def seleccionar_flex(context, base, referer, token, cliente, origen, destino, timeout):
    """Prueba primero el CP real y luego 1010, solo si FLEX no está disponible."""
    for cp in dict.fromkeys((str(origen).strip(), '1010')):
        if not cp:
            continue
        data = await _solicitar(context, base, '/guias/getServiciosByCp',
            {'_token': token, 'cliente_id': str(cliente), 'sender_cp': cp, 'comprador_cp': str(destino)},
            referer, 'Consultar servicio FLEX', timeout)
        if not isinstance(data, list):
            raise ErrorEtiqueta('Epresis devolvió una lista de servicios inesperada.')
        matches = [item for item in data if isinstance(item, dict) and
                   str(item.get('descripcion', '')).strip().casefold() == 'flex' and item.get('id')]
        if len(matches) == 1:
            return cp, str(matches[0]['id'])
        if len(matches) > 1:
            raise ErrorEtiqueta('Epresis devolvió más de un servicio FLEX; no pude elegirlo con seguridad.')
    raise ErrorEtiqueta('FLEX no está disponible con el CP de origen original ni con 1010 para ese destino.')


async def _poner(page, name, value, *, required=False):
    if not value and not required:
        return
    locator = page.locator(f'form:has([name="bulto[]"]) [name="{name}"]').first
    if not await locator.count():
        raise ErrorEtiqueta(f'No encontré el campo {name} en el formulario de Epresis.')
    tag = await locator.evaluate('(el) => el.tagName.toLowerCase()')
    if tag == 'select':
        options = await locator.evaluate('(el) => Array.from(el.options, o => ({value:o.value, text:o.text.trim()}))')
        matches = [o for o in options if str(o['value']).casefold() == str(value).casefold() or
                   o['text'].casefold() == str(value).strip().casefold()]
        if len(matches) != 1:
            raise ErrorEtiqueta(f'No pude seleccionar {name}: verificá el valor en Epresis.')
        await locator.select_option(value=str(matches[0]['value']))
    else:
        # Epresis conserva estas observaciones en el formulario aunque oculte
        # sus controles. FormData envía los valores si siguen habilitados.
        if name in {'obs1', 'obs2', 'obs3', 'obs4', 'other_info', 'datosenvios_observaciones'} and not await locator.is_visible():
            applied = await locator.evaluate("""(el, value) => {
              if (!el.form || el.matches(':disabled') || el.readOnly ||
                  !(el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement)) return false;
              el.value = value;
              el.dispatchEvent(new Event('input', {bubbles: true}));
              el.dispatchEvent(new Event('change', {bubbles: true}));
              return true;
            }""", str(value))
            if not applied:
                raise ErrorEtiqueta(f'Epresis no habilitó la observación {name}. No se guardó la guía.')
            return
        try:
            await locator.fill(str(value))
            await locator.dispatch_event('change')
            await locator.dispatch_event('blur')
        except Exception as exc:
            raise ErrorEtiqueta(f'No pude completar el campo {name} en Epresis. No se guardó la guía.') from exc


_FORM_REQUESTS = {
    '/sucursales/getSucursalesFromClienteJSON', '/clientes/gestion/getClientesServiciosJSON',
    '/cecos/getCecosByUsuario', '/guias/destinatariosFromClienteJson',
    '/clientes/checkSegurizarActivo', '/guias/getServiciosByCp',
    '/guias/getTiemposFromServicioJSON', '/guias/getDestinosFromTiemposAndServicioJSON',
    '/guias/aforoByCp', '/guias/searchDepositoByCliente', '/sucursales/localidades',
    '/sucursales/sucursales-terceros', '/precios/adicionales-paqueteria-from-cliente',
    '/precios/adicionalesRetiroJSON', '/guias/calcularImporteOnLine',
}


@contextmanager
def _consultas_formulario(page, base):
    """Espera las consultas del formulario sin depender del tráfico global de jQuery."""
    pending = {}
    origin = urlsplit(base).netloc

    def started(request):
        url = urlsplit(request.url)
        if url.netloc == origin and url.path in _FORM_REQUESTS:
            pending[request] = url.path

    def finished(request):
        pending.pop(request, None)

    async def wait(timeout):
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout / 1000
        quiet_since = loop.time()
        while loop.time() < deadline:
            if pending:
                quiet_since = loop.time()
            elif loop.time() - quiet_since >= 0.2:
                return
            await asyncio.sleep(0.05)
        paths = ', '.join(sorted(set(pending.values())))
        raise ErrorEtiqueta(f'Epresis no terminó de cargar el formulario ({paths}). No se guardó la guía.')

    listeners = {'request': started, 'requestfinished': finished, 'requestfailed': finished}
    for name, listener in listeners.items():
        page.on(name, listener)
    try:
        yield wait
    finally:
        for name, listener in listeners.items():
            page.remove_listener(name, listener)


async def calcular_importe(page, timeout, token=''):
    """Pide el cálculo real de Epresis y aplica sus resultados antes de guardar."""
    try:
        response = await page.evaluate("""async ({timeout, token}) => {
          const item = document.querySelector('[name="bulto[]"]');
          const form = item?.form || item?.closest('form');
          if (!form) return {error: 'No encontré el formulario de ítems.'};
          const params = new URLSearchParams(new FormData(form));
          const extras = document.querySelector('form#frm2');
          if (extras && extras !== form) {
            for (const [name, value] of new FormData(extras)) params.append(name, value);
          }
          if (!params.get('_token') && token) params.set('_token', token);
          const result = await fetch('/guias/calcularImporteOnLine', {
            method: 'POST', credentials: 'same-origin',
            headers: {'Accept': 'application/json', 'X-Requested-With': 'XMLHttpRequest',
                      'Content-Type': 'application/x-www-form-urlencoded;charset=UTF-8'},
            body: params.toString(), signal: AbortSignal.timeout(timeout)
          });
          return {status: result.status, text: await result.text()};
        }""", {'timeout': timeout, 'token': token})
    except Exception as exc:
        raise ErrorEtiqueta('No pude consultar el cálculo de Epresis. No se guardó la guía.') from exc
    if response.get('error'):
        raise ErrorEtiqueta(response['error'] + ' No se guardó la guía.')
    if response.get('status') != 200:
        raise ErrorEtiqueta(f"Epresis rechazó el cálculo (HTTP {response.get('status')}). No se guardó la guía.")
    try:
        data = json.loads(response.get('text', ''))
        if not isinstance(data, dict):
            raise ValueError('El cálculo no devolvió un objeto.')
        if str(data.get('status')) != '1':
            detail = data.get('text') or data.get('message') or 'Epresis no confirmó el cálculo.'
            if isinstance(detail, dict):
                detail = detail.get('message') or detail.get('error') or detail.get('status') or 'Epresis no confirmó el cálculo.'
            raise ErrorEtiqueta(f'No pude calcular el importe: {str(detail)[:300]} No se guardó la guía.')
        result = data['message']
        items = result['productos_finales']
        if not isinstance(result, dict) or result.get('status') != 'ok' or len(items) != 1:
            raise ValueError('El cálculo no fue confirmado para un ítem.')
        item = items[0]
        if float(item['bultos']) != 1 or float(item['peso']) != 1:
            raise ValueError('El cálculo no corresponde a un bulto de 1 kg.')
        values = {
            'total_bultos': result['retiro_bultos'], 'total_peso': result['retiro_peso'],
            'precio[]': item['valor_item'], 'peso_final[]': item['peso_mayor'],
            'flete': result['retiro_precio'], 'seguro': result.get('importe_seguro') or 0,
            'totalFlete': result['importe_total_flete'],
        }
        optional = {'volumetrico[]': item.get('volumetrico'),
                    'bulto_por_peso_final': result.get('retiro_bulto_por_peso_final'),
                    'total_peso_excedente': result.get('retiro_peso_exceso'),
                    'retiro_importe_exceso': result.get('retiro_importe_exceso')}
        for value in values.values():
            if not math.isfinite(float(value)) or float(value) < 0:
                raise ValueError('Epresis devolvió un valor inválido.')
        for value in optional.values():
            if value is not None and (not math.isfinite(float(value)) or float(value) < 0):
                raise ValueError('Epresis devolvió un valor inválido.')
        if float(values['total_bultos']) != 1 or float(values['total_peso']) != 1:
            raise ValueError('Los totales no corresponden a un bulto de 1 kg.')
    except (ValueError, TypeError, KeyError, IndexError, json.JSONDecodeError) as exc:
        raise ErrorEtiqueta('Epresis no confirmó el cálculo del bulto y su importe. '
                            f'No se guardó la guía. Dato de cálculo: {exc}.') from exc
    missing = await page.evaluate("""({values, optional}) => {
      const missing = [];
      for (const [name, value] of Object.entries({...values, ...optional})) {
        if (value === null || value === undefined) continue;
        const form = document.querySelector('[name="bulto[]"]')?.form;
        const fields = [...(form?.elements || [])].filter(el => el.name === name && !el.disabled);
        if (!fields.length && Object.hasOwn(values, name)) missing.push(name);
        for (const field of fields) field.value = String(value);
      }
      return missing;
    }""", {'values': values, 'optional': optional})
    if missing:
        raise ErrorEtiqueta('Epresis no mostró los campos del cálculo: ' + ', '.join(missing) + '. No se guardó la guía.')


async def capturar_png(page, base, guia, carpeta):
    target = Path(carpeta) / f'etiqueta_{guia}.png'
    if target.exists():
        with target.open('rb') as image:
            if image.read(8) == b'\x89PNG\r\n\x1a\n':
                return target
        raise ErrorEtiqueta(f'Ya hay un archivo inválido con el nombre {target.name}. Podés abrir el enlace de Epresis.')
    response = await page.goto(url_etiqueta(base, guia), wait_until='networkidle', timeout=45000)
    if response and response.status >= 400:
        raise ErrorEtiqueta(f'La guía {guia} se creó, pero la etiqueta respondió HTTP {response.status}.')
    await page.evaluate("async () => { await document.fonts.ready; await Promise.all(Array.from(document.images, i => i.decode().catch(() => {}))); }")
    found = await page.evaluate("""guia => {
      const nodes = [...document.querySelectorAll('body *')].filter(e => {
        const t = e.innerText || ''; const r = e.getBoundingClientRect();
        return /remitente/i.test(t) && /destinatario/i.test(t) && t.includes(guia) && r.width >= 150 && r.height >= 150;
      });
      nodes.sort((a,b) => {const x=a.getBoundingClientRect(), y=b.getBoundingClientRect(); return x.width*x.height-y.width*y.height;});
      if (!nodes.length) return false;
      nodes[0].setAttribute('data-smartpost-etiqueta', '1'); return true;
    }""", str(guia))
    if not found:
        raise ErrorEtiqueta(f'La guía {guia} se creó, pero no pude identificar la etiqueta para guardarla en PNG.')
    Path(carpeta).mkdir(parents=True, exist_ok=True)
    await page.locator('[data-smartpost-etiqueta="1"]').screenshot(path=str(target), animations='disabled')
    return target


async def _guardar_guia(page, api, base, remito, timeout, on_status, *, token=''):
    # Carga de guías contiene otros botones Guardar para modales y adicionales.
    button = page.locator('form#formulario:has([name="rto_cliente"]) button#save-button:visible')
    if not await button.count():
        button = page.get_by_role('button', name=re.compile(r'^guardar(?:\s+(?:gu[ií]a|env[ií]o))?$', re.I))
    if await button.count() != 1:
        raise ErrorEtiqueta(f'No pude identificar el botón Guardar de Epresis. No se envió el remito {remito}.')
    form = await button.evaluate("""(el, token) => {
      const form = el.form || el.closest('form') || document.querySelector('[name="bulto[]"]')?.form;
      if (form && token) {
        let field = form.querySelector('input[name="_token"]');
        if (!field) {
          field = document.createElement('input');
          field.type = 'hidden';
          field.name = '_token';
          form.append(field);
        }
        if (!field.value) field.value = token;
      }
      const fields = !form || form.noValidate || el.formNoValidate ? [] : [...form.elements]
        .filter(field => field.name && field.willValidate && !field.validity.valid)
        .map(field => field.name);
      return {fields, remito: form?.elements.namedItem('rto_cliente')?.value ?? null};
    }""", token)
    if form['remito'] is not None and form['remito'] != remito:
        raise ErrorEtiqueta(f'El formulario cambió el remito {remito}. No se guardó la guía.')
    if form['fields']:
        fields = ', '.join(dict.fromkeys(form['fields']))
        raise ErrorEtiqueta(f'Epresis requiere corregir estos campos: {fields}. No se envió el remito {remito}.')
    origin = urlsplit(base)
    def is_save(request):
        url = urlsplit(request.url)
        return (request.method == 'POST' and (url.scheme, url.netloc) == (origin.scheme, origin.netloc)
                and url.path.rstrip('/') == '/guias/store_multiitems')

    sent = False
    dialogs = []

    def track(request):
        nonlocal sent
        if is_save(request):
            sent = True

    async def dismiss_dialog(dialog):
        dialogs.append(dialog.message[:250])
        await dialog.dismiss()

    page.on('request', track)
    page.on('dialog', dismiss_dialog)
    try:
        async with page.expect_response(lambda response: is_save(response.request), timeout=timeout) as pending:
            await button.click(timeout=timeout)
        response = await pending.value
    except Exception as exc:
        if not sent:
            try:
                dialogs.extend(await page.locator('.swal-text:visible, .sweet-alert.showSweetAlert:visible p').all_inner_texts())
            except Exception:
                pass
            detail = f' Epresis mostró: {dialogs[-1].strip()[:250]}' if dialogs else ''
            raise ErrorEtiqueta(f'No se detectó el envío del formulario de Epresis para el remito {remito}.{detail}') from exc
        return await _verificar_guardado(api, remito, on_status, exc)
    finally:
        page.remove_listener('request', track)
        page.remove_listener('dialog', dismiss_dialog)

    if response.status == 419:
        raise ErrorEtiqueta(f'La sesión de Epresis venció antes de guardar {remito}. Volvé a intentar.')
    if response.status in {401, 403, 422}:
        await _json(response, f'Guardar guía del remito {remito}')
    try:
        data = await _json(response, 'Guardar guía')
    except ErrorEtiqueta as exc:
        return await _verificar_guardado(api, remito, on_status, exc)
    if isinstance(data, dict) and str(data.get('status')) in {'0', 'False'}:
        detail = str(data.get('text') or data.get('message') or 'Epresis rechazó los datos del formulario.')[:300]
        raise ErrorEtiqueta(f'Epresis rechazó la guía para {remito}. {detail}')
    try:
        return guia_guardada(data)
    except GuardadoSinConfirmar as exc:
        return await _verificar_guardado(api, remito, on_status, exc)


async def _verificar_guardado(api, remito, on_status, error):
    """Busca el remito exacto cuando se perdió la confirmación del guardado."""
    on_status(f'Verificando en Epresis si se guardó el remito {remito}…')
    logger = logging.getLogger(__name__)
    logger.warning('Respuesta de guardado inconclusa para %s (%s)', remito, type(error).__name__)
    verified = False
    for attempt in range(2):
        if attempt:
            await asyncio.sleep(1)
        try:
            guide = await remito_existe(api, remito, devolver_guia=True)
        except Exception:
            logger.exception('No pude verificar el guardado del remito %s', remito)
        else:
            verified = True
            if guide:
                return guide
    detail = f' Última respuesta: {error}' if isinstance(error, ErrorEtiqueta) else ''
    verification = ('La búsqueda del remito todavía no muestra una guía.' if verified
                    else 'No pude consultar el remito en Epresis para verificarlo.')
    raise GuardadoSinConfirmar(
        f'Se intentó enviar {remito}, pero Epresis no confirmó el guardado. {verification}{detail}'
    ) from error


async def _crear_una(page, context, api, settings, pedido, remito, carpeta, on_status, on_created=None, *, reutilizar=False):
    base, timeout = settings['base_url'].rstrip('/'), int(settings.get('request_timeout_ms', 30000))
    if reutilizar:
        guide = await remito_existe(api, remito, devolver_guia=True)
        if guide:
            on_status(f'Guía {guide} existente. Recuperando la etiqueta…')
            return await _preparar_resultado(page, base, guide, remito, carpeta, on_created, existente=True)
    elif await remito_existe(api, remito):
        raise ErrorEtiqueta(f'El remito {remito} ya existe en Epresis. No se creó otra guía.')
    form_url = base + '/guias/nueva-guia-v2'
    response = await page.goto(form_url, wait_until='domcontentloaded', timeout=timeout)
    if response and response.status >= 400:
        raise ErrorEtiqueta(f'No pude abrir Carga de guías (HTTP {response.status}).')
    from app.descarga.auth import extract_csrf_token
    token = await extract_csrf_token(page)
    with _consultas_formulario(page, base) as esperar:
        await _completar_formulario(page, context, api, base, form_url, pedido, remito, token, timeout,
                                    esperar, on_status)
    on_status(f'{remito}: guardando la guía en Epresis…')
    guia = await _guardar_guia(page, api, base, remito, timeout, on_status, token=token)
    on_status(f'Guía {guia} creada. Preparando PNG…')
    return await _preparar_resultado(page, base, guia, remito, carpeta, on_created)


async def _completar_formulario(page, context, api, base, form_url, pedido, remito, token, timeout, esperar, on_status):
    cliente = str(pedido.get('cliente_id') or '').strip()
    if not cliente:
        candidates = await api.search_clients(str(pedido.get('cliente') or ''))
        matches = [c for c in candidates if str(c.get('empresa') or '').strip().casefold() == str(pedido.get('cliente') or '').strip().casefold()]
        if len(matches) != 1:
            raise ErrorEtiqueta('No pude identificar de forma única el cliente de la guía original.')
        cliente = str(matches[0]['id'])
    client_field = page.locator('[name="cliente_id"]').first
    if await client_field.count() and await client_field.evaluate("el => el.tagName.toLowerCase() === 'select'"):
        await client_field.evaluate("""(el, item) => {
            if (![...el.options].some(o => o.value === item.id)) el.add(new Option(item.name, item.id));
        }""", {'id': cliente, 'name': str(pedido.get('cliente') or cliente)})
    await _poner(page, 'cliente_id', cliente, required=True)
    try:
        await page.wait_for_function("() => !!document.querySelector('[name=sender_cp]')?.value", timeout=timeout)
    except Exception as exc:
        raise ErrorEtiqueta('Epresis no completó los datos de origen al seleccionar el cliente.') from exc
    await esperar(timeout)
    origin = (await page.locator('[name="sender_cp"]').first.input_value()).strip()
    fields = {'rto_cliente': remito, 'apellido_nombre': pedido.get('destinatario', ''),
              'calle': pedido['calle'], 'altura': pedido.get('altura', ''), 'piso': pedido.get('piso', ''),
              'dpto': pedido.get('dpto', ''), 'provincia': pedido['provincia'], 'localidad': pedido['localidad'],
              'cp': pedido['codigo_postal'], 'celular': pedido.get('telefono', ''), 'email': pedido.get('email', ''),
              'empresa': pedido.get('destino_empresa', ''), 'tipo_doc': pedido.get('destino_tipo_doc', ''),
              'documento': pedido.get('destino_documento', ''), 'cuit': pedido.get('destino_cuit', ''),
              'nroSocio': pedido.get('destino_nro_socio', ''),
              'apellido_nombre_autorizado': pedido.get('destino_autorizado', ''),
              'documento_autorizado': pedido.get('destino_documento_autorizado', ''),
              'comprador_tipo_iva': pedido.get('destino_tipo_iva', ''),
              'fecha_servicio': pedido.get('destino_fecha_servicio', ''),
              'hora_desde': pedido.get('destino_hora_desde', ''), 'hora_hasta': pedido.get('destino_hora_hasta', ''),
              'obs1': pedido.get('destino_obs1', ''), 'obs2': pedido.get('destino_obs2', ''),
              'obs3': pedido.get('destino_obs3', ''), 'obs4': pedido.get('destino_obs4', ''),
              'datosenvios_observaciones': observaciones_para_etiqueta(pedido.get('envio_observaciones')),
              'other_info': pedido.get('destino_observaciones', '')}
    for name, value in fields.items():
        await _poner(page, name, value, required=name in {'rto_cliente', 'calle', 'provincia', 'localidad', 'cp'})
    await esperar(timeout)
    cp, service_id = await seleccionar_flex(context, base, form_url, token, cliente, origin, pedido['codigo_postal'], timeout)
    if cp != origin:
        on_status(f'{remito}: FLEX requiere usar el CP de origen 1010.')
        await _poner(page, 'sender_cp', cp, required=True)
        await esperar(timeout)
    try:
        await page.wait_for_function("id => Array.from(document.querySelector('[name=servicio_id]')?.options || []).some(o => o.value === id)", arg=service_id, timeout=timeout)
    except Exception as exc:
        raise ErrorEtiqueta('Epresis no habilitó FLEX en el formulario para esos códigos postales.') from exc
    await _poner(page, 'servicio_id', service_id, required=True)
    await esperar(timeout)
    for name, value in (('bulto[]', '1'), ('peso[]', '1'), ('bultos_reales', '1')):
        await _poner(page, name, value, required=True)
    await esperar(timeout)
    expected = {key: fields[key] for key in ('rto_cliente', 'apellido_nombre', 'calle', 'provincia', 'localidad', 'cp')
                if fields[key]}
    expected.update(cliente_id=cliente, servicio_id=service_id, sender_cp=cp)
    changed = await page.evaluate("""expected => {
      const form = document.querySelector('[name="bulto[]"]')?.form;
      const data = form ? new FormData(form) : new FormData();
      const normalize = value => String(value ?? '').trim().toLowerCase();
      return Object.entries(expected).filter(([name, value]) => {
        const field = form?.elements.namedItem(name);
        const actual = data.get(name);
        const label = actual && field?.selectedOptions?.[0]?.textContent;
        return normalize(actual) !== normalize(value) && normalize(label) !== normalize(value);
      }).map(([name]) => name);
    }""", expected)
    if changed:
        raise ErrorEtiqueta('Epresis modificó los datos antes del cálculo: ' + ', '.join(changed) +
                            '. No se guardó la guía.')
    on_status(f'{remito}: calculando el importe en Epresis…')
    await calcular_importe(page, timeout, token)


async def _preparar_resultado(page, base, guia, remito, carpeta, on_created, *, existente=False):
    result = {'remito': remito, 'guia': guia, 'png': '', 'url': url_etiqueta(base, guia)}
    if existente:
        result['existente'] = True
    if on_created:
        try:
            on_created(dict(result))
        except Exception as exc:
            raise GuardadoSinConfirmar(f'La guía {guia} existe, pero no pude registrar el resultado. Abrí {result["url"]}.') from exc
    try:
        path = await capturar_png(page, base, guia, carpeta)
    except Exception as exc:
        result['png_error'] = f'No pude generar el PNG: {exc}. Podés abrir la etiqueta con su enlace.'
    else:
        result['png'] = str(path)
    return result


async def crear_etiquetas(cfg, pedidos, carpeta, on_status=lambda _message: None, on_created=None, on_result=None,
                         *, reutilizar=False):
    from playwright.async_api import async_playwright
    from app.core.config import epresis_settings, resolve_path
    from app.descarga.auth import ensure_authenticated, extract_csrf_token
    from app.descarga.epresis_api import EpresisAPI
    settings = epresis_settings(cfg)
    base = settings['base_url'].rstrip('/')
    resultados = []
    creados_en_lote = set()
    async with async_playwright() as p:
        profile = resolve_path(cfg, 'epresis_profile'); profile.mkdir(parents=True, exist_ok=True)
        context = await p.chromium.launch_persistent_context(**chromium_options(), user_data_dir=str(profile),
            headless=bool(settings.get('headless', True)), accept_downloads=True, device_scale_factor=2)
        try:
            page = context.pages[0] if context.pages else await context.new_page()
            await ensure_authenticated(page, settings, logging.getLogger('smartpost.etiquetas'))
            arrival = base + str((cfg.get('cambio_estado') or {}).get('arrival_path') or '/guias/arribo_paquetes')
            response = await page.goto(arrival, wait_until='domcontentloaded', timeout=settings['request_timeout_ms'])
            if response and response.status >= 400:
                raise ErrorEtiqueta(f'No pude abrir Epresis para verificar duplicados (HTTP {response.status}).')
            token = await extract_csrf_token(page)
            api = EpresisAPI(context.request, settings, token, logging.getLogger('smartpost.etiquetas'), referer=arrival)
            for pedido in pedidos:
                for item in preparar_remitos(pedido['remito'], pedido['cantidad'], set()):
                    if item.remito in creados_en_lote:
                        raise ErrorEtiqueta(f'El remito {item.remito} ya se creó en este lote. No se repitió.')
                    on_status(f'Creando etiqueta para {item.remito}…')
                    result = await _crear_una(page, context, api, settings, pedido, item.remito, carpeta,
                                             on_status, on_created, reutilizar=reutilizar)
                    resultados.append(result)
                    if on_result:
                        on_result(dict(result))
                    creados_en_lote.add(item.remito)
        finally:
            await context.close()
    return resultados
