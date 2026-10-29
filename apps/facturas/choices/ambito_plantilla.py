"""Ambitos de las plantillas de factura: una general y una por naturaleza (venta / compra)."""

from __future__ import annotations

AMBITO_GENERAL = "GENERAL"
AMBITOS_PLANTILLA_FACTURA: list[tuple[str, str]] = [
    (AMBITO_GENERAL, "General (todas las facturas)"),
    ("VENTA", "Factura de venta (emitida por la empresa)"),
    ("COMPRA", "Factura de compra (recibida por la empresa)"),
]
