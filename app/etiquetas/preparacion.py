"""Datos para preparar etiquetas, sin guardar guías en Epresis."""
from __future__ import annotations

import re
from dataclasses import dataclass


_ALTURA = re.compile(r'[0-9]+[A-Za-z]?')
_DIRECCION = re.compile(
    r'(.+?)\s+(?:(?:n(?:ro\.?|[°º.]|úmero)|#)\s*)?([0-9]+[A-Za-z]?)'
    r'(?=\s*(?:$|[,;]|\b(?:piso|depto\.?|dpto\.?|departamento|unidad|pb)\b))',
    re.IGNORECASE,
)
_CALLE_NUMERADA = re.compile(r'(?:calle|avenida|av\.?|ruta(?: nacional| provincial)?|rn|rp)\s+[0-9]+[A-Za-z]?', re.I)
_SIN_NUMERO = re.compile(r'[, ]+\s*(?:s\s*/?\s*n|sin n[uú]mero)\.?$', re.I)
_ORIGEN_MERCADO_FLEX = re.compile(
    r'^\s*pedido\s+creado\s+desde\s+mercado\s*flex\b'
    r'(?:[ .:/-]+api\b(?:\s+v?\d+(?:\.\d+)*)?(?:\s+pantalla\b)?)?'
    r'[\s.,:;/–-]*',
    re.IGNORECASE,
)


def observaciones_para_etiqueta(value) -> str:
    """Separa el aviso de importación de Mercado Flex de las notas del pedido."""
    lines = str(value or '').splitlines()
    return '\n'.join(clean for line in lines if (clean := _ORIGEN_MERCADO_FLEX.sub('', line).strip()))


def altura_valida(value) -> str:
    text = str(value if value is not None else '').strip()
    return text if _ALTURA.fullmatch(text) else ''


def direccion_etiqueta(calle, altura, domicilio) -> tuple[str, str]:
    """Separa la altura del domicilio sin usar el piso o el departamento."""
    calle = ' '.join(str(calle or '').split())
    domicilio = ' '.join(str(domicilio or '').split())
    altura = altura_valida(altura)
    for direccion in dict.fromkeys(filter(None, (domicilio, calle))):
        sin_numero = _SIN_NUMERO.search(direccion)
        if sin_numero:
            if not calle or direccion == calle:
                calle = direccion[:sin_numero.start()].strip()
            continue
        if _CALLE_NUMERADA.fullmatch(direccion):
            continue
        match = _DIRECCION.match(direccion)
        if not match:
            continue
        nombre, numero = match.groups()
        nombre = nombre.rstrip(' ,')
        if _CALLE_NUMERADA.fullmatch(f'{nombre} {numero}'):
            if not calle or calle.casefold() == direccion.casefold():
                calle = f'{nombre} {numero}'
            continue
        if calle and calle.casefold() not in {nombre.casefold(), direccion.casefold()}:
            continue
        if altura and altura != '0' and numero.casefold() != altura.casefold():
            continue
        return nombre, altura if altura and altura != '0' else numero
    return calle or domicilio, altura or '0'


def cantidad_etiquetas(value) -> int:
    if type(value) is int:
        return value
    if isinstance(value, str) and re.fullmatch(r'[0-9]{1,3}', value.strip()):
        return int(value)
    raise ValueError('Cantidad de etiquetas inválida.')


@dataclass(frozen=True)
class EtiquetaPreparada:
    remito: str
    existente: bool


def preparar_remitos(remito: str, cantidad: int, existentes: set[str]) -> list[EtiquetaPreparada]:
    """Propone sufijos desde 01; nunca sustituye uno existente por otro número."""
    original = str(remito or '').strip()
    if not original:
        raise ValueError('Falta el remito del pedido original.')
    if type(cantidad) is not int or cantidad < 1:
        raise ValueError('La cantidad de etiquetas debe ser al menos uno.')
    conocidos = {str(item).strip() for item in existentes}
    return [EtiquetaPreparada(valor, valor in conocidos)
            for n in range(1, cantidad + 1)
            for valor in (f'{original}-{n:02d}',)]


def datos_faltantes(pedido: dict) -> list[str]:
    """Campos explícitamente marcados como obligatorios en el formulario."""
    campos = (('cliente', 'Cliente'), ('remito', 'Remito'), ('domicilio', 'Dirección'),
              ('provincia', 'Provincia'), ('localidad', 'Localidad'), ('codigo_postal', 'Código postal'))
    return [nombre for clave, nombre in campos if not str(pedido.get(clave) or '').strip()]
