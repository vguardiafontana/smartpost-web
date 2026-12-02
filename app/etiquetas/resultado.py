"""Interpretación conservadora de la respuesta al guardar una guía."""


class GuardadoSinConfirmar(RuntimeError):
    """No se sabe si Epresis creó la guía; no debe reintentarse automáticamente."""


def guia_guardada(respuesta):
    """Devuelve el número solo cuando Epresis confirma inequívocamente la creación."""
    if not isinstance(respuesta, dict) or str(respuesta.get('status', '')) != '1':
        raise GuardadoSinConfirmar('No pude confirmar la creación. Revisá Epresis antes de volver a intentarlo.')
    guia = respuesta.get('guia')
    if isinstance(guia, bool) or not str(guia or '').isdigit() or int(guia) <= 0:
        raise GuardadoSinConfirmar('Epresis no devolvió el número de guía. Revisá antes de volver a intentarlo.')
    return str(guia)
