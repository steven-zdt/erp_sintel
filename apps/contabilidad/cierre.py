"""
Como se identifica el asiento de cierre anual. Modulo aparte: lo leen el servicio que lo genera y los reportes
de resultado, que lo excluyen.
"""

from django.db.models import Q

APP = "contabilidad"
MODELO = "CierreAnual"  # documento_origen_modelo; documento_origen_id = año
CUENTA_UTILIDAD = "360505"
CUENTA_PERDIDA = "361005"


def sin_cierre(anio: int | None = None) -> Q:
    """Filtro de movimientos que deja fuera el asiento de cierre: todos, o solo el de `anio`."""
    cierre = Q(asiento__documento_origen_modelo=MODELO)
    if anio is not None:
        cierre &= Q(asiento__documento_origen_id=anio)
    return ~cierre


def es_cierre(asiento) -> bool:
    return asiento.documento_origen_app == APP and asiento.documento_origen_modelo == MODELO
