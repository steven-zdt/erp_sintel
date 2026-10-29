"""Ambitos de las plantillas de proveedor: una general y una por tipo de persona."""

from __future__ import annotations

AMBITO_GENERAL = "GENERAL"
AMBITOS_PLANTILLA_PROVEEDOR: list[tuple[str, str]] = [
    (AMBITO_GENERAL, "General (todos los proveedores)"),
    ("NATURAL", "Persona natural"),
    ("JURIDICA", "Persona jurídica"),
]
