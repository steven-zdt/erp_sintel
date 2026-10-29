"""Ambitos de las plantillas de gasto: una general y una por cada tipo de gasto."""

from __future__ import annotations

from .categoria_contable import CATEGORIA_CONTABLE_CHOICES

AMBITO_GENERAL = "GENERAL"
AMBITOS_PLANTILLA_GASTO: list[tuple[str, str]] = [
    (AMBITO_GENERAL, "General (todos los tipos de gasto)"),
    *CATEGORIA_CONTABLE_CHOICES,
]
