"""Registro de extractores que fallaron durante un calculo de metricas.

Cada extractor devuelve ceros ante una excepcion (el dashboard no debe caerse por un widget);
sin este registro un fallo era indistinguible de "no hay datos" y se cacheaba o guardaba en el
snapshot como si fuera real. `recolectar_fallos()` deja a quien orquesta saber si el resultado es
completo.
"""

import threading
from contextlib import contextmanager

_local = threading.local()


def registrar_fallo(nombre: str) -> None:
    fallos = getattr(_local, "fallos", None)
    if fallos is not None:
        fallos.append(nombre)


@contextmanager
def recolectar_fallos():
    previo = getattr(_local, "fallos", None)
    _local.fallos = fallos = []
    try:
        yield fallos
    finally:
        _local.fallos = previo
