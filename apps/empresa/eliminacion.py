"""
Eliminacion en cascada de sedes, areas y buzones (decision del usuario 2026-11-30): borrar una sede borra sus
areas; los documentos, empleados y movimientos que la usaban se conservan sin sede. Borrar un buzon borra su
estado y registros de lectura; las facturas ya importadas se conservan.
"""

from apps.core.eliminacion import Eliminacion, antes_de_eliminar


def _sede(sede, eliminacion: Eliminacion) -> None:
    eliminacion.aviso("Los documentos y empleados de la sede se conservan, sin sede.")


def _area(area, eliminacion: Eliminacion) -> None:
    eliminacion.aviso("Los documentos y empleados del area se conservan, sin area.")


def _buzon(buzon, eliminacion: Eliminacion) -> None:
    eliminacion.aviso("Las facturas ya importadas de este buzon se conservan.")


def conectar() -> None:
    antes_de_eliminar("empresa.Sede", _sede)
    antes_de_eliminar("empresa.Area", _area)
    antes_de_eliminar("empresa.MailInboxConfig", _buzon)
