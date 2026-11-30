"""Opciones de contacto y origen explícito de cada número."""
from app.mensajes_choferes.service import normalize_phone


def opciones_telefono(telefono='', celular='', fuente='Epresis', fallback=''):
    opciones = []
    vistos = {}
    for campo, numero in (('Teléfono', telefono), ('Celular', celular)):
        numero = str(numero or '').strip()
        if not numero:
            continue
        try:
            key = normalize_phone(numero)
        except ValueError:
            key = ''.join(c for c in numero if c.isdigit()) or numero
        if key in vistos:
            opciones[vistos[key]]['origen'] += f' y {campo}'
        else:
            vistos[key] = len(opciones)
            opciones.append({'numero': numero, 'origen': f'{campo} · {fuente}'})
    if not opciones and str(fallback or '').strip():
        opciones.append({'numero': str(fallback).strip(), 'origen': f'Número · {fuente}'})
    return opciones
