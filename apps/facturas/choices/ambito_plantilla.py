"""Ambitos de las plantillas de factura: la general y una por tipo de documento que el sistema reconoce
al cargarlo (factura de venta, factura de compra, nota credito, nota debito)."""

from __future__ import annotations

AMBITO_GENERAL = "GENERAL"
AMBITO_VENTA = "VENTA"
AMBITO_COMPRA = "COMPRA"
AMBITO_NOTA_CREDITO = "NOTA_CREDITO"
AMBITO_NOTA_DEBITO = "NOTA_DEBITO"

AMBITOS_PLANTILLA_FACTURA: list[tuple[str, str]] = [
    (AMBITO_GENERAL, "General (documentos sin identificar)"),
    (AMBITO_VENTA, "Factura de venta (la empresa es el emisor)"),
    (AMBITO_COMPRA, "Factura de compra (la empresa es el receptor)"),
    (AMBITO_NOTA_CREDITO, "Nota crédito (CreditNote UBL)"),
    (AMBITO_NOTA_DEBITO, "Nota débito (DebitNote UBL)"),
]


def ambito_de(tipo: str | None, naturaleza: str | None) -> str:
    """Ambito que identifica a un documento ya clasificado: una nota (tipo NC / ND) se reconoce por su
    tipo UBL; una factura (FE), por el rol de la empresa (emisor = venta, receptor = compra). Sin
    naturaleza la factura queda en la general: nunca se inventa."""
    if tipo == "NC":
        return AMBITO_NOTA_CREDITO
    if tipo == "ND":
        return AMBITO_NOTA_DEBITO
    if naturaleza == "VENTA":
        return AMBITO_VENTA
    if naturaleza == "COMPRA":
        return AMBITO_COMPRA
    return AMBITO_GENERAL
