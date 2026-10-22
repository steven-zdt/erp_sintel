"""
Tareas Celery de ingesta de correo -> Document Intake Service.

- fetch_and_process_billing_mail: "Procesar Bandeja Completa". Recorre el buzon
  por UID (historico la primera vez, luego incremental) o por rango de fechas,
  y despacha cada XML al handler de dominio (services.document_intake). Deja
  una fila DocumentProcessing por documento.
- search_billing_mail_candidates: busqueda por rango de fechas SIN persistir
  facturas: puebla MailIngestionCandidate para que el usuario elija que importar.

Este modulo no conoce Facturas/Compras para persistir (eso lo hace el handler
registrado en el dispatcher); si escribe el seguimiento (MailIngestionRun,
DocumentProcessing, MailIngestionCandidate, MailInboxState).

El MailIngestionRun lo crea quien encola la tarea (con su task_id) antes de
encolarla; la tarea solo lo actualiza. Cancelacion cooperativa: la tarea
relee el run y se detiene si esta en CANCEL_REQUESTED.

Diferencias con crm_sintel:
- Single-tenant: sin schema_context ni tenant_schema; el buzon se identifica
  por su uuid (config_uuid), las credenciales salen de get_mailbox_config().
- Bug corregido: el modo UID cortaba el bucle cuando un lote traia menos XML
  que batch_size (comparaba XML encontrados contra mensajes por lote), asi que
  "Procesar Bandeja Completa" se detenia tras el primer lote en cualquier
  buzon con correos sin factura. Ahora se detiene solo cuando el cursor UID
  deja de avanzar.
- Bug corregido: ambas tareas marcaban RUNNING antes de revisar la
  cancelacion, pisando un CANCEL_REQUESTED pedido mientras estaban en cola.
- Bug corregido: la busqueda (que no persiste) marcaba como leidos / movia los
  correos igual que la importacion.
"""

from __future__ import annotations

import logging
from typing import Any

from celery import shared_task
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, ProgrammingError, transaction
from django.utils import timezone

from services.document_intake import DocumentSource, ProcessingStatus, ReceivedDocument
from services.document_intake.dispatcher import dispatcher

logger = logging.getLogger("maildigester")

_RETRY = {
    # Solo transitorios de red/IO. MailboxConnectionError (credenciales, host) no se reintenta.
    "autoretry_for": (ConnectionError, TimeoutError, OSError),
    "retry_backoff": True,
    "retry_jitter": True,
    "max_retries": 5,
}


def _should_abort(task_id: str) -> bool:
    """True si el run se marco CANCEL_REQUESTED (cancelacion cooperativa)."""
    from apps.facturas.models import MailIngestionRun

    try:
        status = MailIngestionRun.objects.only("status").get(task_id=task_id).status
    except MailIngestionRun.DoesNotExist:
        return False
    except Exception:
        logger.warning("maildigester.abort_check_error", extra={"task_id": task_id})
        return False
    return status == MailIngestionRun.Status.CANCEL_REQUESTED


def _update_run(task_id: str, **fields):
    """Actualiza el MailIngestionRun bajo lock. Nunca rompe la tarea si falla."""
    from apps.facturas.models import MailIngestionRun

    try:
        with transaction.atomic():
            run = MailIngestionRun.objects.select_for_update().get(task_id=task_id)
            for k, v in fields.items():
                setattr(run, k, v)
            run.save()
            return run
    except MailIngestionRun.DoesNotExist:
        logger.warning("maildigester.update_run_not_found", extra={"task_id": task_id})
    except Exception as e:
        logger.warning("maildigester.update_run_error", extra={"task_id": task_id, "error": str(e)})
    return None


def _iniciar_run(task_id: str) -> bool:
    """
    PENDING -> RUNNING sin pisar una cancelacion pedida mientras la tarea estaba
    en cola. Devuelve False si hay que cancelar. (El CRM marcaba RUNNING antes de
    revisar la cancelacion: un run cancelado en cola nunca se detenia.)
    """
    from apps.facturas.models import MailIngestionRun

    MailIngestionRun.objects.filter(task_id=task_id).exclude(
        status=MailIngestionRun.Status.CANCEL_REQUESTED
    ).update(status=MailIngestionRun.Status.RUNNING, updated_at=timezone.now())
    return not _should_abort(task_id)


def _cancelar(task_id: str, counts: dict | None = None) -> dict:
    campos = {"status": "CANCELED", "finished_at": timezone.now()}
    if counts is not None:
        campos["counts"] = counts
    _update_run(task_id, **campos)
    return {"ok": False, "canceled": True, "counts": counts or {}}


def _clasificar_excepcion(exc: Exception) -> str:
    """Decide COMO se loggea/cuenta un error de documento, nunca SI se loggea."""
    if isinstance(exc, PermissionError):
        return "security"
    if isinstance(exc, ConnectionError | TimeoutError | OSError):
        return "transient"
    if isinstance(exc, ImportError | AttributeError | ProgrammingError | NameError | TypeError):
        return "programming"
    if isinstance(exc, IntegrityError):
        return "domain"
    if isinstance(exc, DjangoValidationError | ValueError | KeyError):
        return "validation"
    return "unknown"


def _procesar_item_xml(item: dict, *, task_id: str, run_id: int, counts: dict[str, int]) -> None:
    """Un XML: parsear -> despachar al handler -> registrar DocumentProcessing. Muta `counts`."""
    from apps.facturas.models import DocumentProcessing
    from services.document_ingest.ingest_service import ingest_document

    source_filename = item.get("source_filename") or "ubl.xml"

    def _registrar(**campos):
        DocumentProcessing.objects.create(
            run_id=run_id, source=DocumentSource.EMAIL, filename=source_filename, **campos
        )

    try:
        xml_text = item["xml_text"]
        xml_bytes = xml_text.encode("utf-8") if isinstance(xml_text, str) else xml_text

        parsed, status_code = ingest_document(
            content=xml_bytes,
            filename=source_filename,
            mime_type="application/xml",
            kind_hint="xml",
            preview=True,  # document_ingest solo parsea
            async_mode=False,
        )
        dto = parsed.get("dto") if status_code == 200 and not parsed.get("error") else None
        if not dto:
            counts["errors"] += 1
            detalle = parsed.get("message") or parsed.get("error") or "empty_dto"
            logger.warning(
                "maildigester.parse_error",
                # "message" es atributo reservado de LogRecord: usar otra clave.
                extra={
                    "task_id": task_id,
                    "source_filename": source_filename,
                    "error_detail": detalle,
                },
            )
            _registrar(status=ProcessingStatus.INVALID, error_message=detalle)
            return

        # El dto viaja en metadata para que el handler no vuelva a parsear.
        doc_type = dto.get("type") or dto.get("document_type") or ""
        document = ReceivedDocument(
            source=DocumentSource.EMAIL,
            content=xml_bytes,
            filename=source_filename,
            mime_type="application/xml",
            document_type=doc_type,
            message_id=item.get("source_email_id"),
            metadata={"dto": dto},
        )
        result = dispatcher.dispatch(document)

        _registrar(
            document_id=document.document_id,
            document_type=doc_type,
            handler=result.handler,
            domain=result.domain,
            status=result.status,
            numero=result.metadata.get("numero"),
            error_message="; ".join(result.errors) if result.errors else None,
        )

        if result.status == ProcessingStatus.SUCCESS:
            counts["imported"] += 1
        elif result.status == ProcessingStatus.DUPLICATE:
            counts["duplicates"] += 1
        else:
            # INVALID / FAILED / REQUIRES_REVIEW / PARTIAL: nunca un exito falso.
            counts["errors"] += 1
            logger.warning(
                "maildigester.import_error",
                extra={
                    "task_id": task_id,
                    "status": str(result.status),
                    "handler": result.handler,
                    "errors": result.errors,
                },
            )

    except Exception as e:
        error_type = _clasificar_excepcion(e)
        counts["errors"] += 1
        log_fn = logger.error if error_type in ("programming", "security") else logger.warning
        log_fn(
            "maildigester.process_error",
            exc_info=True,
            extra={
                "task_id": task_id,
                "source_filename": source_filename,
                "error_type": error_type,
                "error": str(e),
            },
        )
        _registrar(status=ProcessingStatus.FAILED, error_message=str(e))


def _estado_final(counts: dict[str, int]) -> str:
    if counts["errors"] == 0:
        return "SUCCESS"
    if counts["imported"] > 0 or counts["duplicates"] > 0:
        return "PARTIAL_SUCCESS"
    return "FAILED"


@shared_task(bind=True, name="services.maildigester.tasks.fetch_and_process_billing_mail", **_RETRY)
def fetch_and_process_billing_mail(
    self,
    config_uuid: str,
    limit_messages: int = 50,
    naturaleza: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
):
    """
    Correo -> XML UBL -> Facturas.

    Sin fechas: por UID, en lotes de `limit_messages` mensajes hasta agotar el
    buzon, avanzando MailInboxState.last_seen_uid tras cada lote.
    Con date_from/date_to ("YYYY-MM-DD"): una pasada por rango acotada por
    limit_messages que NUNCA mueve el cursor (busqueda fuera de banda).
    """
    from apps.empresa.services import get_mailbox_config
    from apps.facturas.models import MailIngestionRun
    from apps.facturas.services.inbox_state import get_or_create_inbox_state, update_inbox_state
    from services.maildigester import pipeline

    task_id = self.request.id
    logger.info("maildigester.start", extra={"task_id": task_id, "config_uuid": str(config_uuid)})

    try:
        if not _iniciar_run(task_id):
            return _cancelar(task_id)

        # Credenciales desde BD (nunca en el payload de la tarea).
        mailbox_config = get_mailbox_config(config_uuid)
        run_id = MailIngestionRun.objects.only("id").get(task_id=task_id).id

        counts = {"processed": 0, "xml_detected": 0, "imported": 0, "duplicates": 0, "errors": 0}
        abortar = lambda: _should_abort(task_id)  # noqa: E731
        current_uid = None

        if date_from or date_to:
            mode = f"rango de fechas ({date_from or '...'} a {date_to or '...'})"
            xml_items, _ = pipeline.collect_invoice_xml_from_mailbox_by_date_range(
                mailbox_config,
                date_from=date_from,
                date_to=date_to,
                limit_messages=limit_messages,
                naturaleza=naturaleza,
                should_abort=abortar,
            )
            counts["xml_detected"] += len(xml_items)
            for item in xml_items:
                if abortar():
                    return _cancelar(task_id, counts)
                counts["processed"] += 1
                _procesar_item_xml(item, task_id=task_id, run_id=run_id, counts=counts)
        else:
            current_uid = get_or_create_inbox_state(config_uuid).last_seen_uid
            mode = (
                "historico completo"
                if current_uid is None
                else f"incremental (desde UID {current_uid + 1})"
            )
            while True:
                if abortar():
                    return _cancelar(task_id, counts)

                xml_items, last_uid = pipeline.collect_invoice_xml_from_mailbox_by_uid(
                    mailbox_config,
                    start_uid=current_uid,
                    batch_size=limit_messages,
                    naturaleza=naturaleza,
                    should_abort=abortar,
                )
                counts["xml_detected"] += len(xml_items)
                for item in xml_items:
                    if abortar():
                        return _cancelar(task_id, counts)
                    counts["processed"] += 1
                    _procesar_item_xml(item, task_id=task_id, run_id=run_id, counts=counts)

                # Fin del buzon: el cursor no avanzo (lote sin mensajes nuevos).
                if last_uid is None or last_uid == current_uid:
                    break
                update_inbox_state(config_uuid, last_uid, len(xml_items))
                current_uid = last_uid

        final_status = _estado_final(counts)
        _update_run(task_id, status=final_status, counts=counts, finished_at=timezone.now())
        logger.info(
            "maildigester.end",
            extra={"task_id": task_id, "counts": counts, "status": final_status, "mode": mode},
        )
        return {
            "ok": final_status != "FAILED",
            "status": final_status,
            "counts": counts,
            "last_uid": current_uid,
        }

    except Exception as e:
        logger.error("maildigester.task_failure", exc_info=True, extra={"task_id": task_id})
        _update_run(task_id, status="FAILED", finished_at=timezone.now(), summary={"error": str(e)})
        # Celery reintenta solo si es transitorio (autoretry_for).
        raise


def _crear_candidato_desde_item(
    item: dict, *, run_id: int, empresa_nit: str | None, counts: dict[str, int]
) -> None:
    """
    Persiste UN MailIngestionCandidate desde un InvoiceXMLDTO. Nunca despacha ni
    crea Factura/DocumentProcessing: eso ocurre cuando el usuario importa.
    """
    import hashlib
    from datetime import date
    from decimal import Decimal, InvalidOperation
    from email.utils import parsedate_to_datetime

    from apps.facturas.models import Factura, MailIngestionCandidate
    from apps.facturas.services.mail_ingestion_service import construir_metadata_candidato
    from apps.facturas.utils.ubl_parser import fast_get_cufe

    xml_text = item.get("xml_text") or ""
    sha256 = hashlib.sha256(xml_text.encode("utf-8")).hexdigest()

    # Dedup dentro del run (p. ej. reintento de un lote); la unicidad real es el CUFE.
    if MailIngestionCandidate.objects.filter(run_id=run_id, sha256=sha256).exists():
        return

    raw_uid = item.get("source_email_id")
    try:
        message_uid = int(raw_uid)
    except TypeError, ValueError:
        message_uid = None

    meta_msg = item.get("metadata") or {}
    received_at = None
    if meta_msg.get("fecha_recepcion"):
        try:
            received_at = parsedate_to_datetime(meta_msg["fecha_recepcion"])
        except TypeError, ValueError:
            received_at = None

    base = {
        "message_uid": message_uid,
        "message_id": str(raw_uid) if raw_uid is not None else None,
        "received_at": received_at,
        "asunto": (meta_msg.get("asunto") or "")[:500],
        "remitente": (meta_msg.get("remitente") or "")[:255],
        "source_filename": (item.get("source_filename") or "")[:255],
        "xml_text": xml_text,
    }

    def _guardar(**campos):
        MailIngestionCandidate.objects.get_or_create(
            run_id=run_id, sha256=sha256, defaults={**base, **campos}
        )

    # Pre-chequeo barato por CUFE: si la factura ya existe no se parsea el XML,
    # y la fila se enriquece con los datos de la Factura real.
    cufe_rapido = fast_get_cufe(xml_text.encode("utf-8")) if xml_text else None
    if cufe_rapido:
        existente = (
            Factura.objects.filter(cufe=cufe_rapido)
            .values(
                "numero", "fecha_emision", "emisor_razon_social", "receptor_razon_social", "total"
            )
            .first()
        )
        if existente:
            fecha = existente["fecha_emision"]
            _guardar(
                cufe=cufe_rapido,
                numero=existente["numero"],
                fecha_emision=fecha.date() if hasattr(fecha, "date") else fecha,
                emisor_razon_social=existente["emisor_razon_social"],
                receptor_razon_social=existente["receptor_razon_social"],
                total=existente["total"],
                status=MailIngestionCandidate.Status.ALREADY_IMPORTED,
                validation_message="Ya existe una factura con este CUFE.",
            )
            counts["already_imported"] += 1
            return

    try:
        metadata = construir_metadata_candidato(item, empresa_nit=empresa_nit)
    except Exception as e:
        # Un XML corrupto queda como FAILED y nunca bloquea el resto del lote.
        _guardar(
            status=MailIngestionCandidate.Status.FAILED,
            validation_message=f"No se pudo parsear el XML: {e}",
        )
        counts["errors"] += 1
        return

    fecha_emision = None
    if metadata.get("fecha_emision"):
        try:
            fecha_emision = date.fromisoformat(str(metadata["fecha_emision"])[:10])
        except ValueError:
            fecha_emision = None

    total = None
    try:
        if metadata.get("total") not in (None, ""):
            total = Decimal(str(metadata["total"]))
    except InvalidOperation, ValueError:
        total = None

    # READY solo con pertenencia confirmada; False/None quedan para revision.
    belongs = metadata.get("belongs_to_tenant")
    _guardar(
        dto=metadata.get("dto") or {},
        numero=metadata.get("numero"),
        fecha_emision=fecha_emision,
        emisor_nit=metadata.get("emisor_nit"),
        emisor_razon_social=metadata.get("emisor_razon_social"),
        receptor_nit=metadata.get("receptor_nit"),
        receptor_razon_social=metadata.get("receptor_razon_social"),
        total=total,
        moneda=metadata.get("moneda"),
        cufe=metadata.get("cufe"),
        belongs_to_tenant=belongs,
        validation_message=metadata.get("validation_message"),
        status=(
            MailIngestionCandidate.Status.READY
            if belongs is True
            else MailIngestionCandidate.Status.REQUIRES_REVIEW
        ),
    )
    counts["new_candidates"] += 1


@shared_task(bind=True, name="services.maildigester.tasks.search_billing_mail_candidates", **_RETRY)
def search_billing_mail_candidates(
    self,
    config_uuid: str,
    date_from: str | None,
    date_to: str | None,
    limit_messages: int = 50,
):
    """
    Busca facturas en un rango de fechas y deja candidatos (staging) sin
    persistir nada ni mover el cursor UID.

    Sin truncamiento silencioso: obtiene TODOS los UIDs del rango y los recorre
    en lotes de `limit_messages`, hasta el tope settings.MAILDIGESTER_SEARCH_MAX_MESSAGES,
    que si se excede queda reportado en counts/summary. Publica el progreso
    (status SEARCHING + counts) tras cada lote para el polling del frontend.
    """
    from django.conf import settings

    from apps.empresa.models import Empresa
    from apps.empresa.services import get_mailbox_config
    from apps.facturas.models import MailIngestionRun
    from services.maildigester import pipeline

    task_id = self.request.id
    logger.info(
        "maildigester.search_start", extra={"task_id": task_id, "config_uuid": str(config_uuid)}
    )

    try:
        if not _iniciar_run(task_id):
            return _cancelar(task_id)

        # Busqueda sin persistir: no marcar como leidos ni mover los correos (el CRM
        # los finalizaba igual que al importar, y un buzon con "mover a Procesados"
        # perdia de la bandeja correos que nadie habia importado).
        mailbox_config = {
            **get_mailbox_config(config_uuid),
            "mark_as_seen": False,
            "move_processed_to": None,
        }
        empresa = Empresa.get_solo()
        empresa_nit = empresa.nit if empresa else None
        run_id = MailIngestionRun.objects.only("id").get(task_id=task_id).id

        counts: dict[str, Any] = {
            "processed": 0,
            "xml_detected": 0,
            "new_candidates": 0,
            "already_imported": 0,
            "unsupported": 0,
            "errors": 0,
        }
        unsupported_events: list[dict] = []

        def _on_unsupported(_evento: str, detalle: dict) -> None:
            unsupported_events.append(detalle)
            counts["unsupported"] += 1

        all_uids = pipeline.search_uids_by_date_range(
            mailbox_config, date_from=date_from, date_to=date_to
        )
        max_msgs = getattr(settings, "MAILDIGESTER_SEARCH_MAX_MESSAGES", 2000)
        truncated = len(all_uids) > max_msgs
        all_uids = all_uids[:max_msgs]

        batch_size = max(1, limit_messages)
        for i in range(0, len(all_uids), batch_size):
            if _should_abort(task_id):
                return _cancelar(task_id, counts)

            batch_uids = all_uids[i : i + batch_size]
            xml_items = pipeline.collect_invoice_xml_for_uid_batch(
                mailbox_config,
                uids=batch_uids,
                should_abort=lambda: _should_abort(task_id),
                on_unsupported_archive=_on_unsupported,
            )
            counts["processed"] += len(batch_uids)
            counts["xml_detected"] += len(xml_items)

            for item in xml_items:
                try:
                    _crear_candidato_desde_item(
                        item, run_id=run_id, empresa_nit=empresa_nit, counts=counts
                    )
                except Exception as e:
                    counts["errors"] += 1
                    logger.warning(
                        "maildigester.search_item_error",
                        exc_info=True,
                        extra={"task_id": task_id, "error": str(e)},
                    )

            _update_run(task_id, status="SEARCHING", counts=counts)

        summary: dict[str, Any] = {"unsupported_events": unsupported_events[:50]}
        if truncated:
            counts["truncated"] = True
            summary["truncation_notice"] = (
                f"La busqueda encontro mas de {max_msgs} mensajes en el rango y se detuvo en "
                "ese tope por seguridad. Use un rango de fechas mas corto para revisar el resto."
            )

        _update_run(
            task_id,
            status="READY_FOR_REVIEW",
            counts=counts,
            summary=summary,
            finished_at=timezone.now(),
        )
        logger.info("maildigester.search_end", extra={"task_id": task_id, "counts": counts})
        return {"ok": True, "status": "READY_FOR_REVIEW", "counts": counts}

    except Exception as e:
        logger.error("maildigester.search_task_failure", exc_info=True, extra={"task_id": task_id})
        _update_run(task_id, status="FAILED", finished_at=timezone.now(), summary={"error": str(e)})
        raise
