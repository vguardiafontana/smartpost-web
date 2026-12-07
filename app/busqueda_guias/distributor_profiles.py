"""Coincidencias conservadoras entre perfiles de un mismo distribuidor."""
import re
import unicodedata

from app.mensajes_choferes.service import normalize_phone


def _digits(value):
    return re.sub(r'\D', '', str(value or ''))


def _tokens(value):
    text = unicodedata.normalize('NFKD', str(value or ''))
    text = ''.join(char for char in text if not unicodedata.combining(char)).upper()
    words = re.findall(r'[A-Z]+', text)
    # Son etiquetas de perfil, no partes de la identidad de la persona.
    return [word for word in words if word not in {'PRAM', 'PRPM', 'PR', 'AM', 'PM', 'APP'}]


def related_phones(dni, name, rows):
    """Prioriza DNI; sin DNI exige nombre completo y devuelve todos los números distintos."""
    target_dni, target_words = _digits(dni), _tokens(name)
    exact, by_name = [], []
    for row in rows:
        candidate_dni = _digits(row.get('dni') or row.get('documento') or row.get('codigo'))
        candidate_name = str(row.get('name') or ' '.join(str(row.get(k) or '') for k in ('nombre', 'apellido'))).strip()
        candidate_words = _tokens(candidate_name)
        if target_dni and candidate_dni and target_dni != candidate_dni:
            continue
        same_dni = bool(target_dni and candidate_dni == target_dni)
        target_set, candidate_set = set(target_words), set(candidate_words)
        similar = (len(target_set) >= 2 and len(candidate_set) >= 2 and
                   (target_set <= candidate_set or candidate_set <= target_set) and
                   abs(len(target_set) - len(candidate_set)) <= 1)
        if not (same_dni or similar):
            continue
        values = [row.get('telefono'), row.get('celular'), row.get('phone')]
        for value in values:
            try:
                normalized = normalize_phone(value or '')
            except ValueError:
                continue
            entry = {'numero': str(value).strip(), 'origen': 'Perfil alternativo · ' + (candidate_name or 'mismo DNI'),
                     'normalizado': normalized, 'dni_exacto': same_dni}
            (exact if same_dni else by_name).append(entry)
    chosen = exact or by_name
    unique = {}
    for item in chosen:
        unique.setdefault(item['normalizado'], item)
    return list(unique.values())
