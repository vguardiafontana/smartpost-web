"""Opciones de contacto y origen explícito de cada número."""
from app.mensajes_choferes.service import normalize_phone


def primer_valido(*valores):
    for valor in valores:
        numero = str(valor or '').strip()
        if numero:
            try:
                normalize_phone(numero)
                return numero
            except ValueError:
                continue
    return ''


def opciones_telefono(telefono='', celular='', fuente='Epresis', fallback=''):
    opciones = []
    vistos = {}
    for campo, numero in (('Celular', celular), ('Teléfono', telefono)):
        numero = str(numero or '').strip()
        if not numero:
            continue
        try:
            key = normalize_phone(numero)
        except ValueError:
            continue
        if key in vistos:
            opciones[vistos[key]]['origen'] += f' y {campo}'
        else:
            vistos[key] = len(opciones)
            opciones.append({'numero': numero, 'origen': f'{campo} · {fuente}'})
    if not opciones and primer_valido(fallback):
        opciones.append({'numero': str(fallback).strip(), 'origen': f'Número · {fuente}'})
    return opciones
