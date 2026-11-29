"""Normalización para abrir WhatsApp desde el teléfono."""
import re
import phonenumbers
from phonenumbers import PhoneNumberFormat, PhoneNumberType

from app.mensajes_choferes.service import normalize_phone


def whatsapp_phone(raw):
    text = str(raw or '').strip()
    try:
        return normalize_phone(text), False
    except ValueError as original:
        # Muchos padrones escriben celulares sin el 15, igual que una línea fija.
        # Solo aceptamos un número nacional completo y comprobamos la versión móvil.
        if not re.fullmatch(r'[\d\s().-]+', text):
            raise original
        digits = re.sub(r'\D', '', text)
        if not (len(digits) == 10 or (len(digits) == 11 and digits.startswith('0'))):
            raise original
        try:
            number = phonenumbers.parse(text, 'AR')
            if number.country_code != 54 or not phonenumbers.is_valid_number(number) or number.extension:
                raise original
            candidate = phonenumbers.parse('+549' + str(number.national_number), None)
            if not phonenumbers.is_valid_number(candidate) or phonenumbers.number_type(candidate) != PhoneNumberType.MOBILE:
                raise original
        except phonenumbers.NumberParseException:
            raise original
        return phonenumbers.format_number(candidate, PhoneNumberFormat.E164), True
