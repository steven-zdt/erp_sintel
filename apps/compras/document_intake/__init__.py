"""
Integracion de Compras con el Document Intake Service.

register() conecta PurchaseDocumentHandler al dispatcher compartido: agregar
un dominio consumidor no requiere tocar IMAP/ZIP/detector/pipeline/Celery ni
el handler de Facturas. Lo llama ComprasConfig.ready().
"""

from __future__ import annotations


def register() -> None:
    from apps.compras.document_intake.purchase_handler import PurchaseDocumentHandler
    from services.document_intake.dispatcher import dispatcher

    dispatcher.register("purchase_document", PurchaseDocumentHandler())
