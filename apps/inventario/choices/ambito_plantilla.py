"""Ambitos de las plantillas de movimiento: una general y una por cada tipo de movimiento manual.

Los traslados entre sedes quedan fuera: sus movimientos los genera el documento de traslado, no
el Kardex manual. Los codigos coinciden con `MovimientoInventario.TipoMovimiento` (una prueba lo
verifica; no se importa el modelo aqui para no crear un import circular).
"""

from __future__ import annotations

AMBITO_GENERAL = "GENERAL"
TIPOS_MOVIMIENTO_MANUAL: list[tuple[str, str]] = [
    ("ENTRADA_COMPRA", "Compra"),
    ("ENTRADA_AJUSTE", "Ajuste (+)"),
    ("ENTRADA_DEVOLUCION", "Devolucion Cliente"),
    ("SALIDA_VENTA", "Venta"),
    ("SALIDA_BAJA", "Baja / Deterioro"),
    ("SALIDA_CONSUMO", "Consumo Interno"),
    ("ASIGNACION_RESPONSABLE", "Asignacion de Responsable"),
    ("TRASLADO_MANTENIMIENTO", "Traslado a Mantenimiento"),
    ("RETORNO_MANTENIMIENTO", "Retorno de Mantenimiento"),
    ("SALIDA_BAJA_ACTIVO", "Baja de Activo"),
]
AMBITOS_PLANTILLA_MOVIMIENTO: list[tuple[str, str]] = [
    (AMBITO_GENERAL, "General (todos los movimientos)"),
    *TIPOS_MOVIMIENTO_MANUAL,
]
