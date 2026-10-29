"""Ambitos de las plantillas de cliente: una general y una por tipo de persona."""

from __future__ import annotations

AMBITO_GENERAL = "GENERAL"
AMBITOS_PLANTILLA_CLIENTE: list[tuple[str, str]] = [
    (AMBITO_GENERAL, "General (todos los clientes)"),
    ("NATURAL", "Persona natural"),
    ("JURIDICA", "Persona jurídica"),
]
