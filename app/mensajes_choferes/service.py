"""Plantillas y preparación de mensajes a choferes."""
from __future__ import annotations

import string
import uuid
from collections import defaultdict
from copy import deepcopy

import phonenumbers
from phonenumbers import NumberParseException, PhoneNumberFormat, PhoneNumberType

VARIABLES = ('pedido', 'guia', 'remito', 'guia_agente', 'cliente', 'servicio', 'destinatario',
             'direccion', 'localidad', 'provincia', 'cp', 'estado', 'chofer', 'dni_chofer', 'guias', 'pedidos')
DETAIL = ('{guia} · {cliente} · {servicio} · {destinatario} · {direccion} · '
          '{localidad} · {provincia} · {cp} · {estado} · {chofer}')
DEFAULT_TEMPLATES = [
    {'id': 'prioridad', 'nombre': 'Entrega prioritaria',
     'individual': 'Buenas, te hablamos de smartpost por el pedido {pedido}\n{detalle}\n*Entregar con prioridad*',
     'agrupado': 'Buenas, te hablamos de smartpost por los siguientes pedidos:\n{pedidos}\n*Entregar con prioridad*', 'required': ['pedido']},
    {'id': 'entregado', 'nombre': 'Figura entregado, pero el cliente dice que no recibió',
     'individual': 'Buenas, te hablamos de smartpost por el pedido {pedido}\n{detalle}\nFigura como entregado y el cliente no recibió. A quien entregaron?',
     'agrupado': 'Buenas, te hablamos de smartpost por los siguientes pedidos:\n{pedidos}\nFigura como entregado y el cliente no recibió. A quien entregaron?', 'required': ['pedido']},
]


def initial_templates(cfg):
    data = cfg.get('mensajes_choferes')
    return deepcopy(DEFAULT_TEMPLATES if data is None else data.get('plantillas', []))


def save_templates(templates):
    from app.core.config import load_config, save_config
    cfg = load_config()
    cfg.setdefault('mensajes_choferes', {})['plantillas'] = deepcopy(templates)
    save_config(cfg)


def normalize_phone(raw):
    try:
        number = phonenumbers.parse(str(raw).strip(), 'AR')
    except NumberParseException as exc:
        raise ValueError('El número no tiene un formato válido. Incluí el código de área.') from exc
    if number.country_code != 54 or not phonenumbers.is_valid_number(number):
        raise ValueError('Revisá el número argentino y el código de área.')
    if phonenumbers.number_type(number) not in (PhoneNumberType.MOBILE, PhoneNumberType.FIXED_LINE_OR_MOBILE):
        raise ValueError('El número debe corresponder a un celular argentino.')
    return phonenumbers.format_number(number, PhoneNumberFormat.E164)


def validate_template(template):
    allowed = set(VARIABLES) | {'detalle'}
    for name in ('individual', 'agrupado'):
        value = template.get(name, '')
        if not value.strip():
            raise ValueError('Completá el texto individual y el agrupado.')
        try:
            for _, field, spec, conversion in string.Formatter().parse(value):
                if field is not None and (field not in allowed or spec or conversion):
                    raise ValueError('Variable no reconocida: {' + field + '}')
        except ValueError as exc:
            raise ValueError('Revisá las llaves y variables de la plantilla: ' + str(exc)) from exc


def values(row):
    result = {key: str(row.get(key, '') or '').strip() for key in VARIABLES}
    result.update({'pedido': str(row.get('entrada') or row.get('guia') or ''),
                   'direccion': str(row.get('domicilio') or ''),
                   'cp': str(row.get('codigo_postal') or ''),
                   'chofer': str(row.get('distribuidor_nombre') or ''),
                   'dni_chofer': str(row.get('distribuidor_dni') or '').strip()})
    return result


def render(template, rows):
    validate_template(template)
    data = [values(row) for row in rows]
    for item in data:
        missing = [field for field in template.get('required', []) if not item.get(field)]
        if missing:
            raise ValueError('Faltan datos obligatorios: ' + ', '.join(missing))
    formatted = []
    for item in data:
        fields = [item[k] for k in ('guia', 'cliente', 'servicio', 'destinatario', 'direccion',
                                     'localidad', 'provincia', 'cp', 'estado') if item[k]]
        driver = ' - '.join(value for value in (item['dni_chofer'], item['chofer']) if value)
        if driver:
            fields.append(driver)
        formatted.append(' · '.join(fields))
    context = dict(data[0])
    context['detalle'] = formatted[0]
    context['guias'] = ', '.join(item['guia'] for item in data if item['guia'])
    context['pedidos'] = '\n'.join('• ' + line for line in formatted)
    return template['agrupado' if len(rows) > 1 else 'individual'].format_map(context)


def prepare(rows, template):
    groups, problems = defaultdict(list), []
    seen = set()
    for row in rows:
        if row.get('error') or not row.get('guia'):
            problems.append((row.get('entrada', ''), row.get('error') or 'Pedido no encontrado'))
            continue
        if row['guia'] in seen:
            continue
        seen.add(row['guia'])
        if not row.get('distribuidor_nombre') or not row.get('distribuidor_id') or not row.get('chofer_verificado'):
            problems.append((row.get('entrada', ''), 'No se verificó la identidad del chofer.'))
            continue
        try:
            phone = normalize_phone(row.get('distribuidor_telefono', ''))
        except ValueError as exc:
            problems.append((row.get('entrada', ''), str(exc)))
            continue
        groups[(str(row['distribuidor_id']), phone)].append(row)
    by_id, by_phone = defaultdict(set), defaultdict(set)
    for identity, phone in groups:
        by_id[identity].add(phone)
        by_phone[phone].add(identity)
    drafts = []
    for (identity, phone), items in groups.items():
        if len(by_id[identity]) != 1 or len(by_phone[phone]) != 1:
            problems.append((items[0].get('entrada', ''), 'Hay números o choferes en conflicto. Revisalos antes de enviar.'))
            continue
        try:
            message = render(template, items)
        except ValueError as exc:
            problems.append((items[0].get('entrada', ''), str(exc)))
            continue
        drafts.append({'id': uuid.uuid4().hex, 'chofer': items[0]['distribuidor_nombre'],
                       'telefono': phone, 'fuente': items[0].get('telefono_fuente', ''),
                       'guias': [item['guia'] for item in items], 'texto': message, 'filas': deepcopy(items)})
    return drafts, problems


async def send_batch(cfg, drafts, account, state, on_progress=None):
    """Envía secuencialmente y detiene el lote ante pérdida de sesión."""
    import asyncio
    import uuid
    from app.delivery.gateway import profile_session, enviar_texto
    from app.delivery.whatsapp import wait_until_logged_in

    batch_id = uuid.uuid4().hex
    state.recover_driver_messages()
    for item in drafts:
        previous = state.conn.execute(
            "SELECT 1 FROM driver_messages WHERE phone=? AND body=? AND status IN ('sending','unconfirmed') LIMIT 1",
            (item['telefono'], item['texto']),
        ).fetchone()
        if previous:
            raise RuntimeError('Este mensaje quedó sin confirmar. Revisá el historial y el chat antes de volver a enviarlo.')
    for item in drafts:
        state.create_driver_message(item, batch_id, account)
    try:
        async with profile_session(cfg, visible=not bool((cfg.get('whatsapp') or {}).get('headless', False))) as context:
            page = context.pages[0] if context.pages else await context.new_page()
            await wait_until_logged_in(page)
            for index, item in enumerate(drafts):
                if index: await asyncio.sleep(3)
                def mark_sending(): state.set_driver_message_status(item['id'], 'sending')
                try:
                    result = await enviar_texto(page, item['telefono'], item['texto'], mark_sending)
                    state.set_driver_message_status(item['id'], result['status'], result['reason'])
                    if on_progress: on_progress(index, result)
                    if result['status'] == 'unconfirmed': break
                except Exception as exc:
                    current = state.conn.execute('SELECT status FROM driver_messages WHERE id=?', (item['id'],)).fetchone()
                    status = 'unconfirmed' if current and current['status'] == 'sending' else 'not_sent'
                    state.set_driver_message_status(item['id'], status, str(exc))
                    if on_progress: on_progress(index, {'status': status, 'reason': str(exc)})
                    break
    except Exception as exc:
        raise RuntimeError('No se pudo continuar el lote. Revisá la sesión de WhatsApp. ' + str(exc)) from exc
    return batch_id
