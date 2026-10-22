"""
Ingesta de facturas por correo (dominio Facturas) -- equivale a
services_mail_ingestion.py de crm_sintel.

- enqueue_mail_ingestion / enqueue_mail_search: crean el MailIngestionRun y
  encolan la tarea de services/maildigester (solo el uuid del buzon viaja en
  el payload; las credenciales las lee la tarea de BD).
- list_candidates / import_selected_candidates: staging de la busqueda por fechas.
- construir_metadata_candidato: metadatos + pertenencia a la empresa de un XML.

No se porto el preview sincronico (preview_mail_ingestion + endpoint
update-inbox-state del CRM): su unico consumidor en el frontend
(mostrarListaPendientes) no tenia llamadores desde que "Sincronizar Buzon" usa
la busqueda con staging. Se retiro junto con ese JS.

Diferencias con crm_sintel (single-tenant; buzon, runs y candidatos por uuid):
- El task_id se genera ANTES de crear el run y se pasa a apply_async, que se
  dispara en transaction.on_commit. El CRM creaba el run con task_id="PENDING"
  (columna unica: dos encolados simultaneos chocaban con IntegrityError) y lo
  completaba despues de encolar (un worker rapido podia no encontrar su run).
"""

from __future__ import annotations

import base64
import logging
import uuid as uuid_module
from typing import Any

from django.db import transaction
from django.utils import timezone

from apps.empresa.models import MailInboxConfig
from apps.facturas.models import (
    DocumentProcessing,
    MailIngestionCandidate,
    MailIngestionRun,
)

logger = logging.getLogger(__name__)

CANDIDATO_IMPORTABLE = (
    MailIngestionCandidate.Status.READY,
    MailIngestionCandidate.Status.REQUIRES_REVIEW,
    MailIngestionCandidate.Status.FAILED,
    MailIngestionCandidate.Status.DETECTED,
)


ERROR_COLA_NO_DISPONIBLE = (
    "No se pudo encolar la tarea: la cola de procesamiento (Celery/Redis) no esta disponible."
)


def get_config_activa(config_uuid) -> MailInboxConfig:
    """Raises MailInboxConfig.DoesNotExist si no existe o esta inactiva."""
    return MailInboxConfig.objects.only("id", "uuid").get(uuid=config_uuid, is_active=True)


def _encolar(tarea, *, config: MailInboxConfig, started_by, search_criteria=None, kwargs):
    task_id = str(uuid_module.uuid4())
    run = MailIngestionRun.objects.create(
        task_id=task_id,
        mailbox_config=config,
        started_by=started_by,
        search_criteria=search_criteria or {},
        counts={"processed": 0, "xml_detected": 0},
    )
    payload = {"config_uuid": str(config.uuid), **kwargs}

    def _despachar():
        try:
            tarea.apply_async(kwargs=payload, task_id=task_id)
        except Exception as e:
            # Broker caido: el run quedaba PENDING para siempre (y la peticion daba 500).
            logger.error("ingesta_correo.encolar_fallo task_id=%s: %s", task_id, e, exc_info=True)
            MailIngestionRun.objects.filter(
                pk=run.pk, status=MailIngestionRun.Status.PENDING
            ).update(
                status=MailIngestionRun.Status.FAILED,
                finished_at=timezone.now(),
                summary={"error": ERROR_COLA_NO_DISPONIBLE},
            )

    transaction.on_commit(_despachar)
    return run


def enqueue_mail_ingestion(
    *,
    config_uuid,
    limit_messages: int = 50,
    started_by=None,
    date_from: str | None = None,
    date_to: str | None = None,
) -> MailIngestionRun:
    """ "Procesar Bandeja Completa": importa todo (por UID, o por rango sin mover el cursor)."""
    from services.maildigester.tasks import fetch_and_process_billing_mail

    return _encolar(
        fetch_and_process_billing_mail,
        config=get_config_activa(config_uuid),
        started_by=started_by,
        kwargs={"limit_messages": limit_messages, "date_from": date_from, "date_to": date_to},
    )


def enqueue_mail_search(
    *,
    config_uuid,
    date_from: str,
    date_to: str,
    limit_messages: int = 50,
    started_by=None,
) -> MailIngestionRun:
    """Busqueda por rango de fechas que solo deja candidatos (nunca persiste facturas)."""
    from services.maildigester.tasks import search_billing_mail_candidates

    criterios = {"date_from": date_from, "date_to": date_to, "limit_messages": limit_messages}
    return _encolar(
        search_billing_mail_candidates,
        config=get_config_activa(config_uuid),
        started_by=started_by,
        search_criteria=criterios,
        kwargs=criterios,
    )


# --- Staging de candidatos ---


def list_candidates(run: MailIngestionRun, status: str | None = None):
    qs = MailIngestionCandidate.objects.filter(run=run)
    if status:
        qs = qs.filter(status=status)
    return qs.order_by("id")


def import_selected_candidates(*, run: MailIngestionRun, candidate_uuids: list) -> dict[str, Any]:
    """
    Importa solo los candidatos elegidos, re-validando en servidor: del cliente
    solo se aceptan los uuid, nunca XML/DTO/totales.

    - select_for_update(skip_locked=True): un doble clic no importa dos veces;
      la segunda peticion salta los candidatos ya tomados.
    - El handler re-parsea el XML (no se le pasa candidate.dto: al pasar por
      JSONField los Decimal quedaron como str y ItemFactura fallaba al multiplicar).
    - La idempotencia fiscal (CUFE) sigue en guardar_desde_dto().
    - Un candidato roto no bloquea al resto (cada uno en su transaccion).
    """
    from services.document_intake import DocumentSource, ProcessingStatus, ReceivedDocument
    from services.document_intake.dispatcher import dispatcher

    counts = {"imported": 0, "duplicates": 0, "errors": 0, "skipped": 0}
    results: list[dict[str, Any]] = []

    for candidate_uuid in candidate_uuids:
        try:
            with transaction.atomic():
                candidate = (
                    MailIngestionCandidate.objects.select_for_update(skip_locked=True)
                    .filter(uuid=candidate_uuid, run=run, status__in=CANDIDATO_IMPORTABLE)
                    .first()
                )
                if candidate is None:
                    # Tomado por otra peticion, ya importado o ajeno a este run.
                    counts["skipped"] += 1
                    continue

                dto = candidate.dto or {}
                document = ReceivedDocument(
                    source=DocumentSource.EMAIL,
                    content=candidate.xml_text.encode("utf-8"),
                    filename=candidate.source_filename or "ubl.xml",
                    mime_type="application/xml",
                    document_type=dto.get("type") or dto.get("document_type") or "",
                    message_id=str(candidate.message_uid) if candidate.message_uid else None,
                )
                result = dispatcher.dispatch(document)

                candidate.document_processing = DocumentProcessing.objects.create(
                    run=run,
                    document_id=document.document_id,
                    source=document.source,
                    filename=document.filename,
                    document_type=document.document_type,
                    handler=result.handler,
                    domain=result.domain,
                    status=result.status,
                    numero=result.metadata.get("numero"),
                    error_message="; ".join(result.errors) if result.errors else None,
                )
                if result.status == ProcessingStatus.SUCCESS:
                    candidate.status = MailIngestionCandidate.Status.IMPORTED
                    counts["imported"] += 1
                elif result.status == ProcessingStatus.DUPLICATE:
                    candidate.status = MailIngestionCandidate.Status.DUPLICATE
                    counts["duplicates"] += 1
                else:
                    candidate.status = (
                        MailIngestionCandidate.Status.REJECTED
                        if result.status == ProcessingStatus.INVALID
                        else MailIngestionCandidate.Status.FAILED
                    )
                    counts["errors"] += 1
                candidate.save(update_fields=["status", "document_processing", "updated_at"])

                results.append(
                    {
                        "candidate_uuid": str(candidate.uuid),
                        "status": candidate.status,
                        "numero": result.metadata.get("numero"),
                        "error": "; ".join(result.errors) if result.errors else None,
                    }
                )
        except Exception as e:
            logger.error(
                "import_selected_candidates: candidato %s: %s", candidate_uuid, e, exc_info=True
            )
            counts["errors"] += 1
            results.append(
                {"candidate_uuid": str(candidate_uuid), "status": "FAILED", "error": str(e)}
            )

    return {"ok": True, **counts, "results": results}


def construir_metadata_candidato(xml_item: dict, *, empresa_nit: str | None) -> dict[str, Any]:
    """
    Parsea un InvoiceXMLDTO del pipeline y arma los metadatos + la validacion de
    pertenencia a la empresa que el usuario ve antes de decidir si importa.

    Misma forma que pending_invoices del preview del CRM: numero, fecha_emision,
    emisor/receptor nit + razon_social, subtotal, impuestos, total, moneda,
    cufe, source_email_id, source_filename, belongs_to_tenant,
    validation_message, xml_text, dto, file_bytes_b64.

    Raises:
        ValueError: si el XML no se pudo parsear (el llamador decide como reportarlo).
    """
    from apps.facturas.services.business_service import FacturaBusinessService, same_nit
    from services.document_ingest.ingest_service import ingest_document

    xml_text = xml_item.get("xml_text", "")
    xml_bytes = xml_text.encode("utf-8")
    result, _status = ingest_document(
        xml_bytes,
        filename=xml_item.get("source_filename", "unknown"),
        mime_type="application/xml",
        kind_hint="xml",
        preview=True,
        async_mode=False,
    )
    dto = (result or {}).get("dto")
    if not dto:
        raise ValueError("No se pudo extraer el DTO del XML (document_ingest).")

    emisor = dto.get("emisor", {})
    receptor = dto.get("receptor", {})
    totales = dto.get("totales", {})
    identificadores = dto.get("identificadores", {})

    # Misma regla de NIT/naturaleza que la persistencia real (guardar_desde_dto).
    belongs_to_tenant = None  # None = no validado
    validation_message = None
    try:
        emisor_nit_raw = emisor.get("nit")
        receptor_nit_raw = receptor.get("nit")
        normalizar = FacturaBusinessService.normalize_document_number
        if not empresa_nit:
            validation_message = "No se pudo validar (empresa no configurada)"
        elif not same_nit(emisor_nit_raw, empresa_nit) and not same_nit(
            receptor_nit_raw, empresa_nit
        ):
            belongs_to_tenant = False
            validation_message = (
                f"No pertenece a la empresa (Emisor NIT: {normalizar(emisor_nit_raw)}, "
                f"Receptor NIT: {normalizar(receptor_nit_raw)} != "
                f"NIT empresa: {normalizar(empresa_nit)})"
            )
        else:
            belongs_to_tenant = True
            naturaleza = FacturaBusinessService._resolver_naturaleza(
                emisor_nit_raw, receptor_nit_raw, empresa_nit
            )
            validation_message = {
                "VENTA": "VENTA (emitida por esta empresa)",
                "COMPRA": "COMPRA (recibida por esta empresa)",
            }.get(naturaleza, "Revisar (naturaleza ambigua)")
    except Exception as e:
        logger.warning("construir_metadata_candidato: error validando NIT: %s", e)
        belongs_to_tenant = None
        validation_message = f"Error en validacion: {e}"

    return {
        "numero": dto.get("numero"),
        "fecha_emision": dto.get("fecha_emision"),
        "emisor_nit": emisor.get("nit"),
        "emisor_razon_social": emisor.get("razon_social"),
        "receptor_nit": receptor.get("nit"),
        "receptor_razon_social": receptor.get("razon_social"),
        "subtotal": totales.get("subtotal", "0.00"),
        "impuestos": totales.get("impuestos", "0.00"),
        "total": totales.get("total", "0.00"),
        "moneda": totales.get("moneda", "COP"),
        "cufe": identificadores.get("cufe") or identificadores.get("uuid"),
        "source_email_id": xml_item.get("source_email_id", "unknown"),
        "source_filename": xml_item.get("source_filename", "unknown"),
        "belongs_to_tenant": belongs_to_tenant,
        "validation_message": validation_message,
        "xml_text": xml_text,
        "dto": dto,
        "file_bytes_b64": base64.b64encode(xml_bytes).decode("utf-8"),
    }
