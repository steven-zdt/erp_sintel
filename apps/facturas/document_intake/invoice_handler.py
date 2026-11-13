"""
InvoiceHandler -- consumidor de Facturas del Document Intake Service.

Traduce un ReceivedDocument generico al pipeline real de Facturas
reutilizando FacturaBusinessService.guardar_desde_dto(): parsing via
document_ingest (sin duplicar el parser UBL), persistencia, naturaleza,
vinculacion cliente/proveedor e idempotencia por CUFE/CUDE.

Cubre factura (invoice), nota credito (creditnote) y nota debito (debitnote):
guardar_desde_dto() ya distingue entre ellas.

Diferencias con crm_sintel:
- Sin `metadata["empresa_id"]`: la empresa es el singleton (guardar_desde_dto
  responde 422 si no esta configurada).
- Los rechazos de negocio de guardar_desde_dto (4xx: NC duplicada, empresa sin
  configurar, documento de tercero...; o ValidationError: NIT ajeno al emisor y
  al receptor) son INVALID con su mensaje real. El CRM los reportaba FAILED, y
  los 4xx con el texto "error" (leia `message`, que no siempre viene).
  FAILED queda para errores tecnicos.
"""

from __future__ import annotations

from django.core.exceptions import ValidationError as DjangoValidationError

from services.document_intake.contracts import (
    ProcessingResult,
    ProcessingStatus,
    ReceivedDocument,
)

INVOICE_DOCUMENT_TYPES = frozenset({"invoice", "creditnote", "debitnote"})


class InvoiceHandler:
    """Handler de Facturas (factura / nota credito / nota debito)."""

    def can_handle(self, document: ReceivedDocument) -> bool:
        doc_type = (document.document_type or "").split(".")[0].lower()
        return doc_type in INVOICE_DOCUMENT_TYPES

    def _result(self, document, status, errors=None, metadata=None) -> ProcessingResult:
        return ProcessingResult(
            status=status,
            document_id=document.document_id,
            source=document.source,
            handler=type(self).__name__,
            domain="facturas",
            errors=errors or [],
            metadata=metadata or {},
        )

    def handle(self, document: ReceivedDocument) -> ProcessingResult:
        from apps.facturas.services.business_service import FacturaBusinessService

        # Si el canal ya parseo el documento para conocer su tipo (necesario para
        # el ruteo), adjunta el dto en metadata["dto"] y no se parsea dos veces.
        # Sin el, el handler es autosuficiente (canales UPLOAD/API).
        dto = document.metadata.get("dto")
        if dto is None:
            from services.document_ingest.ingest_service import ingest_document

            parsed, status_code = ingest_document(
                content=document.content,
                filename=document.filename,
                mime_type=document.mime_type or "application/xml",
                kind_hint="xml",
                preview=True,  # document_ingest solo parsea; persiste este handler
                async_mode=False,
            )
            if status_code != 200 or parsed.get("error") or not parsed.get("dto"):
                FacturaBusinessService._derivar_a_revision_manual(
                    parsed,
                    document.content,
                    document.filename,
                    origen="CORREO" if "EMAIL" in str(document.source).upper() else "CARGA",
                )
                return self._result(
                    document,
                    ProcessingStatus.INVALID,
                    errors=[parsed.get("message") or parsed.get("error") or "parse_error"],
                )
            dto = parsed["dto"]

        content_bytes = (
            document.content
            if isinstance(document.content, bytes)
            else document.content.encode("utf-8")
        )
        try:
            payload, code = FacturaBusinessService.guardar_desde_dto(
                dto=dto,
                xml_text=content_bytes.decode("utf-8"),
                file_bytes=content_bytes,
                file_type="xml",
                aceptar_ajena=bool(document.metadata.get("aceptado_por_usuario")),
            )
        except DjangoValidationError as exc:
            # Rechazo de negocio lanzado como excepcion (ej. NIT ajeno al emisor y al receptor).
            return self._result(document, ProcessingStatus.INVALID, errors=list(exc.messages))
        except Exception as exc:
            return self._result(document, ProcessingStatus.FAILED, errors=[str(exc)])

        metadata = {
            "uuid": payload.get("uuid"),
            "numero": payload.get("numero"),
            "naturaleza": payload.get("naturaleza"),
            "cufe": payload.get("cufe") or payload.get("cude"),
        }
        if code == 201:
            return self._result(document, ProcessingStatus.SUCCESS, metadata=metadata)
        if code == 200 and payload.get("created") is False:
            return self._result(document, ProcessingStatus.DUPLICATE, metadata=metadata)

        mensaje = payload.get("message") or payload.get("error") or f"http_{code}"
        status = ProcessingStatus.INVALID if 400 <= code < 500 else ProcessingStatus.FAILED
        return self._result(document, status, errors=[str(mensaje)], metadata=metadata)
