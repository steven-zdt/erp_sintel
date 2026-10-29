"""Ambitos de las plantillas de venta: una general y una por tipo de persona del cliente."""

from __future__ import annotations

AMBITO_GENERAL = "GENERAL"
AMBITOS_PLANTILLA_VENTA: list[tuple[str, str]] = [
    (AMBITO_GENERAL, "General (todas las ventas)"),
    ("NATURAL", "Cliente persona natural"),
    ("JURIDICA", "Cliente persona jurídica"),
]
