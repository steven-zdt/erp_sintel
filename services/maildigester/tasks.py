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

import hashlib
import logging
import time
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


def _sumar(counts: dict[str, Any], clave: str, n: int = 1) -> None:
    counts[clave] = counts.get(clave, 0) + n


def _registrar_item(
    item: dict,
    *,
    run_id: int,
    empresa_nit: str | None,
    counts: dict[str, Any],
    puede_crear: bool = True,
) -> str:
    """
    Registra UN XML hallado en el registro duradero (MailIngestionCandidate, unico por huella SHA-256).

    - Ya registrado (por esta busqueda, otra anterior, otro correo u otro nombre de archivo): solo se actualiza
      `last_seen_*`. Si estaba resuelto (importado, duplicado, rechazado, retirado) NO vuelve a ser pendiente.
    - Nuevo: se evalua (evaluar_xml) y se crea; si `puede_crear` es False (tope de archivos del lote) no se crea.
    Devuelve "conocido", "nuevo" o "limite". Nunca despacha ni crea Factura: eso ocurre cuando el usuario carga.
    """
    import hashlib
    from email.utils import parsedate_to_datetime

    from apps.facturas.models import MailIngestionCandidate
    from apps.facturas.services.mail_ingestion_service import evaluar_xml

    St = MailIngestionCandidate.Status
    xml_text = item.get("xml_text") or ""
    sha256 = hashlib.sha256(xml_text.encode("utf-8")).hexdigest()
    ahora = timezone.now()

    existente = MailIngestionCandidate.objects.filter(sha256=sha256).first()
    if existente is not None:
        MailIngestionCandidate.objects.filter(pk=existente.pk).update(
            last_seen_run_id=run_id, last_seen_at=ahora, updated_at=ahora
        )
        _sumar(
            counts,
            "still_pending"
            if existente.status in MailIngestionCandidate.PENDIENTES
            else "already_registered",
        )
        return "conocido"
    if not puede_crear:
        return "limite"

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

    campos = evaluar_xml(item, empresa_nit=empresa_nit, sha256=sha256)
    try:
        with transaction.atomic():
            MailIngestionCandidate.objects.create(
                run_id=run_id,
                last_seen_run_id=run_id,
                last_seen_at=ahora,
                sha256=sha256,
                message_uid=message_uid,
                message_id=str(raw_uid) if raw_uid is not None else None,
                message_id_header=(meta_msg.get("message_id") or "")[:255],
                attachment_index=meta_msg.get("attachment_index"),
                received_at=received_at,
                asunto=(meta_msg.get("asunto") or "")[:500],
                remitente=(meta_msg.get("remitente") or "")[:255],
                source_filename=(item.get("source_filename") or "")[:255],
                xml_text=xml_text,
                **campos,
            )
    except IntegrityError:
        return "conocido"  # otro worker lo registro en el mismo instante (unicidad por huella)

    estado = campos["status"]
    if estado == St.ALREADY_IMPORTED:
        _sumar(counts, "already_imported")
    elif estado == St.DUPLICATE:
        _sumar(counts, "duplicates")
    elif estado == St.FAILED:
        _sumar(counts, "errors")
    else:
        _sumar(counts, "new_candidates")
    return "nuevo"


def _vincular_archivo_con_candidato(inventario, buzon, uid, item, modelo_candidato) -> None:
    """Enlaza el registro del archivo con el candidato de la bandeja que salio de el. Mejor esfuerzo: el vinculo es
    informativo, nunca debe tumbar el lote."""
    import hashlib

    try:
        meta = item.get("metadata") or {}
        sha = hashlib.sha256((item.get("xml_text") or "").encode("utf-8")).hexdigest()
        candidato = modelo_candidato.objects.filter(sha256=sha).first()
        if candidato is not None:
            inventario.vincular_candidato(
                buzon,
                {
                    "message_uid": uid,
                    "attachment_index": meta.get("attachment_index"),
                    "member_path": meta.get("member_path", ""),
                },
                candidato,
            )
    except Exception:
        logger.warning("maildigester.vinculo_candidato_fallo", exc_info=True)


def _continuar_escaneo(task_id, config_uuid, date_from, date_to, counts, summary, scan) -> None:
    """Encadena el siguiente lote (mismo periodo, `after_uid`) o el siguiente periodo de un escaneo por periodos.

    Se llama con el run ya cerrado (READY_FOR_REVIEW), asi que el buzon esta libre para el encolado. Un fallo
    aqui no invalida el lote ya registrado: el escaneo queda detenido y se ve en su resumen.
    """
    if not scan:
        return
    from django.conf import settings

    from apps.facturas.models import MailIngestionRun
    from apps.facturas.services import mail_ingestion_service as svc

    pendientes = list(scan.get("pendientes") or [])
    lotes = int(scan.get("lotes", 0)) + 1
    if summary.get("has_more"):
        siguiente = (date_from, date_to, summary.get("resume_after_uid"), pendientes)
        if siguiente[2] is None and not counts.get("files_registered"):
            logger.error(
                "maildigester.scan_sin_progreso",
                extra={"task_id": task_id, "scan_id": scan.get("scan_id")},
            )
            return  # mismo punto y 0 archivos nuevos: reintentar seria un bucle
    elif pendientes:
        (desde, hasta), *resto = pendientes
        siguiente = (desde, hasta, None, resto)
    else:
        return  # escaneo completo
    if lotes > int(getattr(settings, "MAILDIGESTER_SCAN_MAX_BATCHES", 500)):
        logger.error(
            "maildigester.scan_tope_de_lotes",
            extra={"task_id": task_id, "scan_id": scan.get("scan_id")},
        )
        return
    try:
        run = MailIngestionRun.objects.select_related("started_by").get(task_id=task_id)
        svc.enqueue_mail_search(
            config_uuid=config_uuid,
            date_from=siguiente[0],
            date_to=siguiente[1],
            after_uid=siguiente[2],
            started_by=run.started_by,
            sender_filter=scan.get("sender_filter"),
            rescan=bool(scan.get("rescan")),
            scan={**scan, "pendientes": siguiente[3], "lotes": lotes},
        )
    except svc.IngestaEnCursoError:
        pass  # un reintento de esta tarea: el siguiente lote ya fue encolado
    except Exception:
        logger.exception("maildigester.scan_encadenado_fallo", extra={"task_id": task_id})


@shared_task(bind=True, name="services.maildigester.tasks.search_billing_mail_candidates", **_RETRY)
def search_billing_mail_candidates(
    self,
    config_uuid: str,
    date_from: str | None,
    date_to: str | None,
    limit_messages: int = 50,
    after_uid: int | None = None,
    scan: dict | None = None,
    sender_filter: str | None = None,
    rescan: bool = False,
):
    """
    Busqueda por rango de fechas con registro duradero de lo hallado: no importa nada ni mueve el cursor UID.

    `sender_filter` (p. ej. "siigo"): solo se revisan los correos cuyo remitente o asunto lo mencionan (si no se pide,
    se usa settings.MAILDIGESTER_SENDER_FILTER). Cada archivo -adjunto o miembro de un comprimido- queda en el
    inventario (MailAttachmentRecord) y su original se exporta a disco sin duplicar. La memoria de escaneo
    (MailMessageScan) evita volver a descargar los correos ya escaneados completos; `rescan=True` la ignora.

    Recorre los mensajes del rango UNO A UNO y en orden de UID (una sola conexion), registrando cada XML
    individualmente. Cada busqueda registra como maximo settings.MAILDIGESTER_MAX_FILES_PER_BATCH archivos NUEVOS
    (20 por defecto): al llegar al tope se detiene y el run queda con summary.has_more y summary.resume_after_uid
    (ultimo mensaje completado) para que la siguiente busqueda continue con `after_uid`. Lo ya registrado no cuenta
    para el tope y no vuelve a ser pendiente (ver _registrar_item). `limit_messages` se acepta por compatibilidad.
    Publica el progreso (status SEARCHING + counts) tras cada mensaje para el polling del frontend.
    `scan` (escaneo por periodos): {scan_id, pendientes: [[desde, hasta], ...], lotes, total_periodos}. Al terminar
    el lote el propio motor encadena el siguiente (mismo periodo con after_uid, o el periodo que sigue).
    """
    from contextlib import closing

    from django.conf import settings

    from apps.empresa.models import Empresa, MailInboxConfig
    from apps.empresa.services import get_mailbox_config
    from apps.facturas.models import MailIngestionCandidate, MailIngestionRun
    from apps.facturas.services import mail_inventory_service as inventario
    from services.maildigester import pipeline
    from services.maildigester.registro import Resultado

    task_id = self.request.id
    logger.info(
        "maildigester.search_start", extra={"task_id": task_id, "config_uuid": str(config_uuid)}
    )
    sender_filter = (
        sender_filter or getattr(settings, "MAILDIGESTER_SENDER_FILTER", "") or ""
    ).strip() or None

    try:
        if not _iniciar_run(task_id):
            return _cancelar(task_id)

        # Busqueda sin persistir facturas: no marcar como leidos ni mover los correos, nunca.
        mailbox_config = {
            **get_mailbox_config(config_uuid),
            "mark_as_seen": False,
            "move_processed_to": None,
        }
        empresa = Empresa.get_solo()
        empresa_nit = empresa.nit if empresa else None
        run_obj = MailIngestionRun.objects.only("id").get(task_id=task_id)
        run_id = run_obj.id
        # El buzon se identifica SIEMPRE por su uuid: cada archivo, correo y carpeta de exportacion pertenece a uno.
        buzon = MailInboxConfig.objects.get(uuid=config_uuid)

        counts: dict[str, Any] = {
            "attachments_seen": 0,  # archivos registrados en el inventario (adjuntos y miembros de comprimidos)
            "messages_without_attachments": 0,
            "skipped_already_scanned": 0,  # correos que la memoria de escaneo ya tenia completos
            "processed": 0,  # mensajes revisados
            "xml_detected": 0,
            "new_candidates": 0,
            "already_imported": 0,
            "duplicates": 0,
            "still_pending": 0,
            "already_registered": 0,
            "unsupported": 0,
            "errors": 0,
            "files_registered": 0,  # archivos NUEVOS de este lote (el tope se mide aqui)
        }
        unsupported_events: list[dict] = []

        def _on_unsupported(_evento: str, detalle: dict) -> None:
            unsupported_events.append(detalle)
            counts["unsupported"] += 1

        por_resultado: dict[str, int] = {}
        # uid -> {primero, files, errors}: alimenta la memoria de escaneo
        stats: dict[int, dict] = {}

        def _on_attachment(registro: dict) -> None:
            st = stats.setdefault(
                registro.get("message_uid"), {"primero": registro, "files": 0, "errors": 0}
            )
            if registro["outcome"] == Resultado.SIN_ADJUNTOS:
                counts["messages_without_attachments"] += 1
                return
            st["files"] += 1
            counts["attachments_seen"] += 1
            por_resultado[registro["outcome"]] = por_resultado.get(registro["outcome"], 0) + 1
            if registro["outcome"] == Resultado.ERROR:
                st["errors"] += 1
            try:
                inventario.registrar_archivo(registro, config=buzon, run=run_obj)
            except Exception:
                st["errors"] += 1
                logger.warning("maildigester.inventario_fallo", exc_info=True)

        all_uids = pipeline.search_uids_by_date_range(
            mailbox_config, date_from=date_from, date_to=date_to, from_contains=sender_filter
        )
        if after_uid is not None:
            all_uids = [u for u in all_uids if u > after_uid]
        if not rescan:
            # Memoria de escaneo: lo ya escaneado completo (misma version del motor) no se vuelve a descargar.
            ya_escaneados = inventario.uids_ya_escaneados(buzon, all_uids)
            counts["skipped_already_scanned"] = len(ya_escaneados)
            all_uids = [u for u in all_uids if u not in ya_escaneados]
        max_msgs = getattr(settings, "MAILDIGESTER_SEARCH_MAX_MESSAGES", 2000)
        truncated = len(all_uids) > max_msgs
        all_uids = all_uids[:max_msgs]
        max_files = max(1, int(getattr(settings, "MAILDIGESTER_MAX_FILES_PER_BATCH", 20)))
        presupuesto = int(getattr(settings, "MAILDIGESTER_BATCH_MAX_SECONDS", 1200))
        inicio = time.monotonic()

        has_more = False
        ultimo_completo: int | None = after_uid
        with closing(
            pipeline.iter_invoice_xml_by_uid(
                mailbox_config,
                uids=all_uids,
                should_abort=lambda: _should_abort(task_id),
                on_unsupported_archive=_on_unsupported,
                on_attachment=_on_attachment,
            )
        ) as mensajes:
            for posicion, (uid, xml_items) in enumerate(mensajes):
                if _should_abort(task_id):
                    return _cancelar(task_id, counts)
                completo = True
                error_en_correo = False
                counts["processed"] += 1
                counts["xml_detected"] += len(xml_items)
                for item in xml_items:
                    try:
                        resultado = _registrar_item(
                            item,
                            run_id=run_id,
                            empresa_nit=empresa_nit,
                            counts=counts,
                            puede_crear=counts["files_registered"] < max_files,
                        )
                    except Exception as e:
                        counts["errors"] += 1
                        error_en_correo = True
                        logger.warning(
                            "maildigester.search_item_error",
                            exc_info=True,
                            extra={"task_id": task_id, "error": str(e)},
                        )
                        continue
                    _vincular_archivo_con_candidato(
                        inventario, buzon, uid, item, MailIngestionCandidate
                    )
                    if resultado == "nuevo":
                        counts["files_registered"] += 1
                    elif resultado == "limite":
                        completo = False  # este correo se revisara de nuevo en el siguiente lote
                        has_more = True
                        break
                if completo:
                    ultimo_completo = uid
                st = stats.get(uid)
                if st:
                    try:
                        inventario.registrar_correo(
                            buzon,
                            run_obj,
                            uid,
                            st["primero"],
                            complete=completo,
                            files=st["files"],
                            errors=st["errors"] + (1 if error_en_correo else 0),
                        )
                    except Exception:
                        logger.warning("maildigester.memoria_escaneo_fallo", exc_info=True)
                _update_run(task_id, status="SEARCHING", counts=counts)
                if has_more:
                    break
                # Presupuesto de tiempo agotado: se corta aqui (el correo ya quedo completo) y se continua despues.
                if time.monotonic() - inicio > presupuesto and posicion + 1 < len(all_uids):
                    has_more = True
                    counts["time_budget_hit"] = True
                    break
                # Tope alcanzado justo al cerrar un correo: si quedan mensajes por revisar, hay otro lote.
                if counts["files_registered"] >= max_files and posicion + 1 < len(all_uids):
                    has_more = True
                    break

        if truncated and not has_more:
            # Tope de mensajes por busqueda: lo que quedo fuera se pide como un lote mas, no se pierde.
            has_more = True
        summary: dict[str, Any] = {
            "buzon": {
                "uuid": str(buzon.uuid),
                "nombre": buzon.nombre,
                "email": buzon.email_address,
            },
            "sender_filter": sender_filter,
            "attachments": {"seen": counts["attachments_seen"], "por_resultado": por_resultado},
            "unsupported_events": unsupported_events[:50],
            "max_files_per_batch": max_files,
            "has_more": has_more,
            "resume_after_uid": ultimo_completo if has_more else None,
        }
        if has_more:
            summary["batch_notice"] = (
                f"Se registraron {counts['files_registered']} archivos nuevos (maximo {max_files} por lote). "
                "Hay mas correos por revisar: busque el siguiente lote."
            )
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
        _continuar_escaneo(task_id, config_uuid, date_from, date_to, counts, summary, scan)
        return {"ok": True, "status": "READY_FOR_REVIEW", "counts": counts}

    except Exception as e:
        logger.error("maildigester.search_task_failure", exc_info=True, extra={"task_id": task_id})
        _update_run(task_id, status="FAILED", finished_at=timezone.now(), summary={"error": str(e)})
        raise


@shared_task(bind=True, name="services.maildigester.tasks.reprocess_exported_files", **_RETRY)
def reprocess_exported_files(self, config_uuid: str):
    """
    Etapa 4 del flujo: procesa y analiza DESDE LOS ARCHIVOS EXPORTADOS A DISCO, sin conectarse al correo.

    Recorre el inventario del buzon (MailAttachmentRecord con resultado UBL y original en disco) y:
    - si el archivo no tiene candidato en la bandeja, lo registra (se analiza igual que en la busqueda);
    - si su candidato quedo FAILED (p. ej. el parser mejoro desde entonces), lo vuelve a evaluar;
    - si ya esta registrado y no fallo, no lo toca (sin duplicados).
    No carga nada a Facturas: deja los hallazgos en la bandeja (la carga sigue siendo una accion aparte).
    """
    from email.utils import format_datetime

    from apps.empresa.models import Empresa, MailInboxConfig
    from apps.facturas.models import MailAttachmentRecord, MailIngestionCandidate, MailIngestionRun
    from apps.facturas.services import mail_inventory_service as inventario
    from apps.facturas.services.mail_ingestion_service import evaluar_xml
    from services.maildigester import almacen, pipeline
    from services.maildigester.clasificador_pdf import clasificar_pdf
    from services.maildigester.pipeline import RESULTADO_PDF
    from services.maildigester.registro import Resultado

    task_id = self.request.id
    logger.info(
        "maildigester.reprocess_start", extra={"task_id": task_id, "config_uuid": str(config_uuid)}
    )
    try:
        if not _iniciar_run(task_id):
            return _cancelar(task_id)

        buzon = MailInboxConfig.objects.get(uuid=config_uuid)
        run_obj = MailIngestionRun.objects.only("id").get(task_id=task_id)
        empresa = Empresa.get_solo()
        empresa_nit = empresa.nit if empresa else None
        counts: dict[str, Any] = {
            "processed": 0,  # archivos del inventario revisados
            "xml_detected": 0,
            "new_candidates": 0,
            "revalidated": 0,
            "already_registered": 0,
            "missing_files": 0,
            "errors": 0,
            "pdf_reviewed": 0,
            "pdf_reclassified": 0,
        }
        St = MailIngestionCandidate.Status

        registros = MailAttachmentRecord.objects.filter(
            mailbox_config=buzon, outcome=Resultado.UBL
        ).exclude(stored_path="")
        for registro in registros.order_by("id").iterator():
            if _should_abort(task_id):
                return _cancelar(task_id, counts)
            counts["processed"] += 1
            try:
                contenido = almacen.leer_original(registro.stored_path)
            except (OSError, ValueError) as exc:
                counts["missing_files"] += 1
                MailAttachmentRecord.objects.filter(pk=registro.pk).update(
                    reason=f"el original exportado no se puede leer: {exc}"[:300]
                )
                continue

            items: list = []
            pipeline._process_file_for_invoice(
                {"filename": registro.filename, "guessed_type": "xml", "content": contenido},
                str(registro.message_uid or ""),
                registro.filename,
                registro.asunto,
                registro.remitente,
                format_datetime(registro.received_at) if registro.received_at else "",
                None,
                items,
                message_id=registro.message_id_header,
                attachment_index=registro.attachment_index,
                member_path=registro.member_path,
            )
            counts["xml_detected"] += len(items)
            for item in items:
                try:
                    sha = hashlib.sha256(item["xml_text"].encode("utf-8")).hexdigest()
                    candidato = MailIngestionCandidate.objects.filter(sha256=sha).first()
                    if candidato is None:
                        _registrar_item(
                            item, run_id=run_obj.id, empresa_nit=empresa_nit, counts=counts
                        )
                    elif candidato.status == St.FAILED:
                        campos = evaluar_xml(item, empresa_nit=empresa_nit, sha256=sha)
                        for campo, valor in campos.items():
                            setattr(candidato, campo, valor)
                        if not candidato.xml_text:
                            candidato.xml_text = item["xml_text"]
                        candidato.last_seen_run_id = run_obj.id
                        candidato.last_seen_at = timezone.now()
                        candidato.save()
                        counts["revalidated"] += 1
                    else:
                        counts["already_registered"] += 1
                    _vincular_archivo_con_candidato(
                        inventario, buzon, registro.message_uid, item, MailIngestionCandidate
                    )
                except Exception:
                    counts["errors"] += 1
                    logger.warning(
                        "maildigester.reprocess_item_error",
                        exc_info=True,
                        extra={"task_id": task_id, "archivo": registro.filename},
                    )
            if counts["processed"] % 25 == 0:
                _update_run(task_id, status="SEARCHING", counts=counts)

        # PDF: se (re)clasifican desde el original exportado (F3). Un PDF nunca crea una factura.
        pdfs = MailAttachmentRecord.objects.filter(
            mailbox_config=buzon,
            outcome__in=(
                Resultado.PDF_SIN_PROCESAR,
                Resultado.PDF_FACTURA,
                Resultado.PDF_OTRO,
                Resultado.PDF_ILEGIBLE,
            ),
        ).exclude(stored_path="")
        for registro in pdfs.order_by("id").iterator():
            if _should_abort(task_id):
                return _cancelar(task_id, counts)
            counts["pdf_reviewed"] += 1
            try:
                clase = clasificar_pdf(almacen.leer_original(registro.stored_path))
            except (OSError, ValueError) as exc:
                counts["missing_files"] += 1
                MailAttachmentRecord.objects.filter(pk=registro.pk).update(
                    reason=f"el original exportado no se puede leer: {exc}"[:300]
                )
                continue
            nuevo = RESULTADO_PDF[clase["tipo"]]
            if nuevo != registro.outcome:
                counts["pdf_reclassified"] += 1
            MailAttachmentRecord.objects.filter(pk=registro.pk).update(
                outcome=nuevo,
                reason=clase["motivo"][:300],
                detected_type=clase["tipo"],
                detected_number=clase["numero"][:60],
                detected_cufe=clase["cufe"][:120],
            )

        summary = {
            "modo": "reproceso_desde_disco",
            "buzon": {
                "uuid": str(buzon.uuid),
                "nombre": buzon.nombre,
                "email": buzon.email_address,
            },
        }
        _update_run(
            task_id,
            status="READY_FOR_REVIEW",
            counts=counts,
            summary=summary,
            finished_at=timezone.now(),
        )
        logger.info("maildigester.reprocess_end", extra={"task_id": task_id, "counts": counts})
        return {"ok": True, "status": "READY_FOR_REVIEW", "counts": counts}

    except Exception as e:
        logger.error("maildigester.reprocess_failure", exc_info=True, extra={"task_id": task_id})
        _update_run(task_id, status="FAILED", finished_at=timezone.now(), summary={"error": str(e)})
        raise
