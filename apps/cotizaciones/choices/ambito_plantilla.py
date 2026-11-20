"""Ambitos de las plantillas de cotizacion: una general y una por cada tipo de cotizacion.

Los codigos son los que ofrece el editor en «Que vendes» (`Cotizacion.tipo_cotizacion`, un campo
libre con MIXTO por defecto); una prueba verifica que el editor no ofrezca otros.
"""

from __future__ import annotations

AMBITO_GENERAL = "GENERAL"
TIPOS_COTIZACION: list[tuple[str, str]] = [
    ("MIXTO", "Mixto"),
    ("PRODUCTOS", "Productos"),
    ("SERVICIOS", "Servicios"),
]
# Modalidad AIU: no es un tipo de «Que vendes»; rige toda cotizacion con `aplica_aiu`.
AMBITO_AIU = "AIU"
AMBITOS_PLANTILLA_COTIZACION: list[tuple[str, str]] = [
    (AMBITO_GENERAL, "General (todas las cotizaciones)"),
    *TIPOS_COTIZACION,
    (AMBITO_AIU, "Cotización con AIU"),
]
