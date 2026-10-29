"""Ambitos de las plantillas de proyecto: una general y una por cada tipo de servicio.

Los codigos coinciden con `Proyecto.TIPO_SERVICIO` (una prueba lo verifica; no se importa el
modelo aqui para no crear un import circular).
"""

from __future__ import annotations

AMBITO_GENERAL = "GENERAL"
TIPOS_SERVICIO_PROYECTO: list[tuple[str, str]] = [
    ("PROYECTO_INTEGRAL", "Proyecto Integral"),
    ("INSTALACION", "Instalacion Tecnica"),
    ("MANTENIMIENTO", "Mantenimiento"),
    ("SUPERVISION", "Supervision/Interventoria"),
    ("CONSULTORIA", "Consultoria"),
]
AMBITOS_PLANTILLA_PROYECTO: list[tuple[str, str]] = [
    (AMBITO_GENERAL, "General (todos los proyectos)"),
    *TIPOS_SERVICIO_PROYECTO,
]
