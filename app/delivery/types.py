"""Tipos compartidos por los motores de WhatsApp."""
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class EstadoSesion:
    motor: str
    estado: str
    cuenta: str | None = None
    codigo: str | None = None


@dataclass(frozen=True)
class Destino:
    tipo: Literal['telefono', 'grupo', 'propio']
    valor: str
    rol: str | None = None


@dataclass(frozen=True)
class DestinoResuelto:
    tipo: str
    id_opaco: str
    etiqueta: str
    cuenta: str
    motor: str


@dataclass(frozen=True)
class Grupo:
    id_opaco: str
    titulo: str


@dataclass(frozen=True)
class Resultado:
    estado: str
    id_envio: str
    referencia: str | None = None
    codigo: str | None = None
    detalle: str = ''
    reintentable: bool = False


@dataclass(frozen=True)
class ResultadoArchivo:
    mode: str
    count: int
    list: str
