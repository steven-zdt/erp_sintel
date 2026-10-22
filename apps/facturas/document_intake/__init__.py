"""
Integracion de Facturas con el Document Intake Service.

register() conecta InvoiceHandler al dispatcher compartido. Lo llama
FacturasConfig.ready() de forma explicita (sin signals).
"""

from __future__ import annotations


def register() -> None:
    from apps.facturas.document_intake.invoice_handler import (
        INVOICE_DOCUMENT_TYPES,
        InvoiceHandler,
    )
    from services.document_intake.dispatcher import dispatcher

    handler = InvoiceHandler()
    for document_type in sorted(INVOICE_DOCUMENT_TYPES):
        dispatcher.register(document_type, handler)
