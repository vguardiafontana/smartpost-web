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
    {'id': 'visita_cliente_en_domicilio', 'nombre': 'Visita · cliente en domicilio',
     'individual': 'Buenas, te hablamos de smartpost por el pedido {pedido}\n{detalle}\nEl cliente indica que hubo una visita y estuvo todo el día en el domicilio y no lo llamaron. ¿Qué pasó con el pedido?',
     'agrupado': 'Buenas, te hablamos de smartpost por los siguientes pedidos:\n{pedidos}\nEl cliente indica que hubo una visita y estuvo todo el día en el domicilio y no lo llamaron. ¿Qué pasó con el pedido?', 'required': ['pedido']},
]


def ensure_visit_template(cfg):
    from app.core.config import save_config
    data = cfg.get('mensajes_choferes')
    if data is None or data.get('visita_incorporada'):
        return
    templates = data.setdefault('plantillas', deepcopy(DEFAULT_TEMPLATES))
    if not any(item.get('id') == 'visita_cliente_en_domicilio' for item in templates):
        templates.append(deepcopy(DEFAULT_TEMPLATES[-1]))
    data['visita_incorporada'] = True
    save_config(cfg)


def initial_templates(cfg):
    data = cfg.get('mensajes_choferes')
    return deepcopy(DEFAULT_TEMPLATES if data is None else data.get('plantillas', []))


def save_templates(templates):
    from app.core.config import load_config, save_config
    cfg = load_config()
    data = cfg.setdefault('mensajes_choferes', {})
    data['plantillas'] = deepcopy(templates)
    data['visita_incorporada'] = True
    save_config(cfg)


def normalize_phone(raw):
    try:
        number = phonenumbers.parse(str(raw).strip(), 'AR')
    except NumberParseException as exc:
        raise ValueError('El número no tiene un formato válido. Incluí el código de área.') from exc
    if number.country_code != 54 or number.extension:
        raise ValueError('Revisá el número argentino y el código de área.')
    # Los padrones suelen guardar celulares como código de área + número,
    # sin el 9 internacional. La asignación de prefijos puede cambiar: para
    # WhatsApp alcanza con comprobar que el largo sea posible en Argentina.
    national = str(number.national_number)
    if len(national) == 10:
        candidate = phonenumbers.parse('+549' + national, None)
        if phonenumbers.is_possible_number(candidate):
            return phonenumbers.format_number(candidate, PhoneNumberFormat.E164)
    elif len(national) == 11 and national.startswith('9') and phonenumbers.is_possible_number(number):
        return phonenumbers.format_number(number, PhoneNumberFormat.E164)
    if not phonenumbers.is_valid_number(number):
        raise ValueError('Revisá el número argentino y el código de área.')
    if phonenumbers.number_type(number) not in (PhoneNumberType.MOBILE, PhoneNumberType.FIXED_LINE_OR_MOBILE):
        # Los celulares suelen guardarse como área + número, sin el 15 ni el 9.
        national = str(number.national_number)
        if len(national) == 10:
            candidate = phonenumbers.parse('+549' + national, None)
            if phonenumbers.is_valid_number(candidate) and phonenumbers.number_type(candidate) == PhoneNumberType.MOBILE:
                number = candidate
            else:
                raise ValueError('El número debe corresponder a un celular argentino.')
        else:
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
        name = str(row.get('distribuidor_nombre') or '').strip()
        identity = str(row.get('distribuidor_id') or '').strip()
        if not name:
            problems.append((row.get('entrada', ''), 'La guía no tiene chofer asignado.'))
            continue
        if not row.get('distribuidor_telefono'):
            reason = ('Elegí el número del chofer.' if row.get('distribuidor_telefonos')
                      else 'Completá el teléfono del chofer.')
            problems.append((row.get('entrada', ''), reason))
            continue
        if not row.get('chofer_verificado'):
            problems.append((row.get('entrada', ''), 'Revisá el número y el chofer antes de enviar.'))
            continue
        if not identity:
            from app.busqueda_guias.distributor_profiles import _tokens
            words = sorted(_tokens(name))
            if len(set(words)) < 2:
                problems.append((row.get('entrada', ''), 'Falta el nombre completo del chofer.'))
                continue
            identity = 'nombre:' + ' '.join(words)
        try:
            phone = normalize_phone(row.get('distribuidor_telefono', ''))
        except ValueError as exc:
            problems.append((row.get('entrada', ''), str(exc)))
            continue
        groups[(identity, phone)].append(row)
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
    import time
    from app.delivery.gateway import operacion, esperar_turno, recordar_despacho
    from app.delivery.types import Destino

    batch_id = uuid.uuid4().hex
    try:
        async with operacion(cfg, prueba=True) as operation:
            state.recover_driver_messages()
            async with operation.lote() as wa:
                session = await wa.estado()
                for item in drafts:
                    state.create_driver_message(item, batch_id, session.cuenta or account)
                for index, item in enumerate(drafts):
                    marked = False

                    def mark_sending():
                        nonlocal marked
                        state.begin_driver_attempt(item['id'], wa.motor,
                                                   time.time() if wa.motor == 'baileys' else None)
                        marked = True
                        if wa.motor == 'baileys':
                            recordar_despacho(state)

                    try:
                        if wa.motor == 'baileys':
                            def inform_wait():
                                if on_progress:
                                    on_progress(index, {'status': 'pending', 'reason': 'Esperando turno para enviar…'})
                            await esperar_turno(cfg, state, inform_wait)
                        elif index:
                            await asyncio.sleep(3)
                        destination = await wa.resolver_destino(Destino('telefono', item['telefono']))
                        result = await wa.enviar_texto(destination, item['texto'], id_envio=item['id'],
                                                       antes_de_enviar=mark_sending)
                        status, reason, reference = result.estado, result.detalle, result.referencia
                    except Exception as exc:
                        status = 'unconfirmed' if marked else 'not_sent'
                        reason, reference = str(exc), None
                    state.finish_driver_attempt(item['id'], status, reason, reference)
                    if on_progress:
                        on_progress(index, {'status': status, 'reason': reason})
                    if status != 'sent':
                        break
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError('No se pudo continuar el lote. Revisá la sesión de WhatsApp. ' + str(exc)) from exc
    return batch_id
