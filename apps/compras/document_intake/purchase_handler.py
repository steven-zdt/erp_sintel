"""
PurchaseDocumentHandler -- Compras como segundo consumidor del Document Intake
Service (portado tal cual del CRM).

ALCANCE DELIBERADO: demuestra que Compras puede registrarse como consumidor
sin tocar el canal ni el handler de Facturas. NO persiste todavia: falta
definir con el dueno de Compras cuando un documento de compra genera una
OrdenCompra/RecepcionCompra real y si dispara Inventario (no se crea
Inventario automaticamente sin regla explicita). Por eso responde
REQUIRES_REVIEW en vez de un SUCCESS que no persiste nada.

Ningun canal emite hoy el tipo "purchase_document": las facturas de compra
(UBL) las procesa InvoiceHandler como naturaleza COMPRA.
"""

from __future__ import annotations

from services.document_intake.contracts import (
    ProcessingResult,
    ProcessingStatus,
    ReceivedDocument,
)

PURCHASE_DOCUMENT_TYPES = frozenset({"purchase_document"})


class PurchaseDocumentHandler:
    """Handler de Compras -- registrado, pendiente de regla de negocio real."""

    def can_handle(self, document: ReceivedDocument) -> bool:
        doc_type = (document.document_type or "").split(".")[0].lower()
        return doc_type in PURCHASE_DOCUMENT_TYPES

    def handle(self, document: ReceivedDocument) -> ProcessingResult:
        return ProcessingResult(
            status=ProcessingStatus.REQUIRES_REVIEW,
            document_id=document.document_id,
            source=document.source,
            handler=type(self).__name__,
            domain="compras",
            warnings=[
                "purchase_document_handler_not_yet_implemented: "
                "requiere definir junto a Compras la regla real de persistencia "
                "(y si corresponde generacion de Inventario) antes de pasar a SUCCESS"
            ],
        )
