"""
Document Intake Service -- contratos transversales para recepcion de
documentos desde multiples canales (EMAIL, UPLOAD, API, IMPORT).

PRINCIPIO CENTRAL: este paquete NO conoce Factura/Venta/Compra/Cliente/
Proveedor/Inventario/Banco/Contabilidad/Nomina. Solo conoce mensaje/adjunto/
archivo/tipo documental/origen. Las apps de dominio registran su propio
DocumentHandler en el `dispatcher` compartido desde su AppConfig.ready()
(ver apps/facturas/document_intake/ y apps/compras/document_intake/).

No duplica el parser UBL ni el pipeline de correo: reutiliza
services.document_ingest (deteccion/normalizacion) y services.maildigester
(canal EMAIL).
"""

from services.document_intake.contracts import (
    DocumentHandler,
    DocumentSource,
    ProcessingResult,
    ProcessingStatus,
    ReceivedDocument,
)
from services.document_intake.dispatcher import DocumentDispatcher, dispatcher

__all__ = [
    "DocumentDispatcher",
    "DocumentHandler",
    "DocumentSource",
    "ProcessingResult",
    "ProcessingStatus",
    "ReceivedDocument",
    "dispatcher",
]
