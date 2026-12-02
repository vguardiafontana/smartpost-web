"""Datos para preparar etiquetas, sin guardar guías en Epresis."""
from __future__ import annotations

from dataclasses import dataclass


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
