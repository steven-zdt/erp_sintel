"""
Ingesta de facturas por correo (dominio Facturas) -- equivale a
services_mail_ingestion.py de crm_sintel.

- enqueue_mail_ingestion / enqueue_mail_search: crean el MailIngestionRun y
  encolan la tarea de services/maildigester (solo el uuid del buzon viaja en
  el payload; las credenciales las lee la tarea de BD).
- list_candidates / import_selected_candidates: staging de la busqueda por fechas.
- pendientes / resumen_bandeja / ignorar_candidato / revalidar_candidato: la bandeja de pendientes.
- construir_metadata_candidato / evaluar_xml: metadatos, pertenencia a la empresa y estado de un XML.

Un buzon admite UN solo run activo a la vez (`IngestaEnCursoError`): dos busquedas simultaneas del mismo buzon
no se aceptan. El registro de archivos es duradero (ver MailIngestionCandidate): nada de lo resuelto vuelve a
aparecer como pendiente.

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
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone

from apps.empresa.models import MailInboxConfig
from apps.facturas.models import (
    DocumentProcessing,
    MailIngestionCandidate,
    MailIngestionRun,
)

logger = logging.getLogger(__name__)

# Solo se cargan a Facturas los candidatos validos para la empresa (READY) o fallidos por un error recuperable
# (FAILED, se reintentan). Los que piden revision (tercero, NIT ambiguo) no se cargan: se revisan o se retiran.
CANDIDATO_IMPORTABLE = tuple(MailIngestionCandidate.CARGABLES)
CANDIDATO_PENDIENTE = tuple(MailIngestionCandidate.PENDIENTES)
RUN_ACTIVO = (
    MailIngestionRun.Status.PENDING,
    MailIngestionRun.Status.RUNNING,
    MailIngestionRun.Status.SEARCHING,
    MailIngestionRun.Status.CANCEL_REQUESTED,
)


class IngestaEnCursoError(Exception):
    """El buzon ya tiene un run activo: no se admite otro hasta que termine."""

    def __init__(self, run: MailIngestionRun):
        super().__init__("Ya hay una ingesta en curso para este buzon.")
        self.run = run


class ImportacionDirectaDeshabilitadaError(Exception):
    """'Procesar bandeja completa' importa sin seleccion del usuario: apagado salvo MAILDIGESTER_ALLOW_DIRECT_IMPORT."""


class CandidatoNoElegibleError(Exception):
    """La accion no aplica al estado actual del candidato."""


ERROR_COLA_NO_DISPONIBLE = (
    "No se pudo encolar la tarea: la cola de procesamiento (Celery/Redis) no esta disponible."
)


def get_config_activa(config_uuid) -> MailInboxConfig:
    """Raises MailInboxConfig.DoesNotExist si no existe o esta inactiva."""
    return MailInboxConfig.objects.only("id", "uuid").get(uuid=config_uuid, is_active=True)


def _liberar_runs_muertos(config: MailInboxConfig) -> None:
    """Un run activo que lleva mas de MAILDIGESTER_RUN_STALE_MINUTES sin terminar se da por muerto (worker caido)."""
    limite = timezone.now() - timedelta(minutes=settings.MAILDIGESTER_RUN_STALE_MINUTES)
    MailIngestionRun.objects.filter(
        mailbox_config=config, status__in=RUN_ACTIVO, started_at__lt=limite
    ).update(
        status=MailIngestionRun.Status.FAILED,
        finished_at=timezone.now(),
        summary={
            "error": "El run no respondio a tiempo (worker caido?): se dio por fallido para liberar el buzon."
        },
    )


def _encolar(tarea, *, config: MailInboxConfig, started_by, search_criteria=None, kwargs):
    task_id = str(uuid_module.uuid4())
    with transaction.atomic():
        # El bloqueo de la fila del buzon serializa los encolados: dos peticiones simultaneas no pasan juntas.
        MailInboxConfig.objects.select_for_update().get(pk=config.pk)
        _liberar_runs_muertos(config)
        activo = (
            MailIngestionRun.objects.filter(mailbox_config=config, status__in=RUN_ACTIVO)
            .order_by("-started_at")
            .first()
        )
        if activo is not None:
            raise IngestaEnCursoError(activo)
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
    """ "Procesar Bandeja Completa": importa todo (por UID, o por rango sin mover el cursor) SIN seleccion del
    usuario. Apagado por defecto: el flujo operativo es buscar -> revisar -> seleccionar -> Cargar."""
    if not settings.MAILDIGESTER_ALLOW_DIRECT_IMPORT:
        raise ImportacionDirectaDeshabilitadaError()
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
    after_uid: int | None = None,
    scan: dict | None = None,
    sender_filter: str | None = None,
    rescan: bool = False,
) -> MailIngestionRun:
    """Busqueda por rango de fechas que solo deja candidatos (nunca persiste facturas).

    Cada busqueda registra como maximo MAILDIGESTER_MAX_FILES_PER_BATCH archivos NUEVOS; si hay mas, el run
    queda con summary.has_more y summary.resume_after_uid: la siguiente busqueda se pide con `after_uid`.

    `sender_filter`: solo los correos cuyo remitente o asunto lo mencionan (p. ej. "siigo"). `rescan`: ignora la
    memoria de escaneo y vuelve a descargar correos ya escaneados completos."""
    from services.maildigester.tasks import search_billing_mail_candidates

    criterios = {"date_from": date_from, "date_to": date_to, "limit_messages": limit_messages}
    if after_uid is not None:
        criterios["after_uid"] = after_uid
    if sender_filter:
        criterios["sender_filter"] = sender_filter
    if rescan:
        criterios["rescan"] = True
    if scan:
        criterios["scan"] = (
            scan  # escaneo por periodos: el motor encadena el siguiente lote/periodo al terminar
        )
    return _encolar(
        search_billing_mail_candidates,
        config=get_config_activa(config_uuid),
        started_by=started_by,
        search_criteria=criterios,
        kwargs=criterios,
    )


def enqueue_reprocess_exported(*, config_uuid, started_by=None) -> MailIngestionRun:
    """Etapa 4: analiza DESDE LOS ARCHIVOS EXPORTADOS A DISCO (sin conectarse al correo) lo que el inventario del buzon
    tiene como factura y aun no esta en la bandeja o quedo FAILED. No carga nada a Facturas."""
    from services.maildigester.tasks import reprocess_exported_files

    return _encolar(
        reprocess_exported_files,
        config=get_config_activa(config_uuid),
        started_by=started_by,
        search_criteria={"modo": "reproceso_desde_disco"},
        kwargs={},
    )


def iniciar_escaneo(
    *,
    config_uuid,
    date_from,
    date_to,
    started_by=None,
    tipo: str = "mes",
    sender_filter: str | None = None,
    rescan: bool = False,
) -> tuple[str, MailIngestionRun]:
    """Escaneo completo de un buzon por periodos (meses por defecto): el MOTOR recorre cada periodo en lotes
    (tope de 20 archivos nuevos y presupuesto de tiempo por lote) y encadena solo el siguiente lote o periodo.
    Solo lectura: no marca ni mueve correos y no carga nada a Facturas (deja los hallazgos en la bandeja).
    Devuelve (scan_id, run del primer lote). Progreso: resumen_escaneo(scan_id)."""
    from services.maildigester.periodos import dividir_en_periodos

    periodos = dividir_en_periodos(date_from, date_to, tipo)
    primero, *resto = periodos
    scan_id = str(uuid_module.uuid4())
    run = enqueue_mail_search(
        config_uuid=config_uuid,
        date_from=primero[0].isoformat(),
        date_to=primero[1].isoformat(),
        started_by=started_by,
        sender_filter=sender_filter,
        rescan=rescan,
        scan={
            "scan_id": scan_id,
            "tipo": tipo,
            "total_periodos": len(periodos),
            "lotes": 0,
            "pendientes": [[d.isoformat(), h.isoformat()] for d, h in resto],
            "sender_filter": sender_filter,
            "rescan": rescan,
        },
    )
    return scan_id, run


_SUMAR = (
    "processed",
    "xml_detected",
    "files_registered",
    "new_candidates",
    "still_pending",
    "already_registered",
    "already_imported",
    "duplicates",
    "unsupported",
    "errors",
)
_TERMINALES = ("READY_FOR_REVIEW", "SUCCESS", "PARTIAL_SUCCESS", "FAILED", "CANCELED")


def resumen_escaneo(scan_id) -> dict[str, Any] | None:
    """Progreso agregado de un escaneo por periodos (suma de todos sus lotes). None si no existe."""
    runs = list(
        MailIngestionRun.objects.filter(search_criteria__scan__scan_id=str(scan_id)).order_by(
            "started_at", "id"
        )
    )
    if not runs:
        return None
    ultimo = runs[-1]
    scan = ultimo.search_criteria.get("scan", {})
    pendientes = len(scan.get("pendientes") or [])
    total = int(scan.get("total_periodos") or 0)
    terminal = ultimo.status in _TERMINALES
    sin_mas = terminal and not ultimo.summary.get("has_more") and not pendientes
    if ultimo.status in ("FAILED", "CANCELED"):
        estado = "DETENIDO"
    elif sin_mas:
        estado = "TERMINADO"
    elif (
        terminal
        and ultimo.summary.get("has_more")
        and ultimo.summary.get("resume_after_uid") is None
        and not (ultimo.counts or {}).get("files_registered")
    ):
        estado = "DETENIDO"  # sin progreso: el motor no encadena para evitar un bucle
    else:
        estado = "EN_CURSO"
    periodo_actual_completo = ultimo.status in (
        "READY_FOR_REVIEW",
        "SUCCESS",
        "PARTIAL_SUCCESS",
    ) and not ultimo.summary.get("has_more")
    totales = {k: sum(int((r.counts or {}).get(k, 0) or 0) for r in runs) for k in _SUMAR}
    actual = [ultimo.search_criteria.get("date_from"), ultimo.search_criteria.get("date_to")]
    return {
        "scan_id": str(scan_id),
        "estado": estado,
        "periodos_total": total,
        "periodos_completados": max(0, total - pendientes - (0 if periodo_actual_completo else 1)),
        "periodo_actual": actual,
        "lotes": len(runs),
        "totales": totales,
        "ultimo_run": {
            "uuid": str(ultimo.uuid),
            "status": ultimo.status,
            "error": ultimo.summary.get("error"),
        },
        "terminado": estado != "EN_CURSO",
    }


# --- Staging de candidatos ---


def list_candidates(run: MailIngestionRun, status: str | None = None):
    """Los archivos que esta busqueda encontro (nuevos) o volvio a ver (ya registrados por otra busqueda)."""
    qs = MailIngestionCandidate.objects.filter(Q(run=run) | Q(last_seen_run=run))
    if status:
        qs = qs.filter(status=status)
    return qs.order_by("id")


def pendientes(config_uuid=None, status: str | None = None):
    """La bandeja: SOLO lo que espera una accion del usuario (nada importado, duplicado, rechazado ni retirado).
    `status` filtra DENTRO de los pendientes (un estado resuelto no devuelve nada)."""
    qs = MailIngestionCandidate.objects.filter(status__in=CANDIDATO_PENDIENTE)
    if status:
        qs = qs.filter(status=status)
    if config_uuid:
        qs = qs.filter(
            Q(run__mailbox_config__uuid=config_uuid)
            | Q(last_seen_run__mailbox_config__uuid=config_uuid)
        )
    return qs.select_related("factura").order_by("-received_at", "id")


def resumen_bandeja() -> dict[str, Any]:
    """Contadores reales (sobre el registro duradero) por estado, y los pendientes en total."""
    por_estado = {
        fila["status"]: fila["n"]
        for fila in MailIngestionCandidate.objects.values("status").annotate(n=Count("id"))
    }
    return {
        "pendientes": sum(por_estado.get(e, 0) for e in MailIngestionCandidate.PENDIENTES),
        "por_estado": por_estado,
        "total_registrados": sum(por_estado.values()),
    }


def ignorar_candidato(candidate: MailIngestionCandidate, perfil) -> MailIngestionCandidate:
    """Retira el archivo de la bandeja. La fila (huella) se conserva: una busqueda futura NO lo vuelve a pendiente."""
    if candidate.status not in MailIngestionCandidate.PENDIENTES:
        raise CandidatoNoElegibleError(
            f"Solo se retiran documentos pendientes (estado actual: {candidate.status})."
        )
    candidate.status = MailIngestionCandidate.Status.IGNORED
    candidate.acted_by = perfil
    candidate.acted_at = timezone.now()
    candidate.save(update_fields=["status", "acted_by", "acted_at", "updated_at"])
    return candidate


def revalidar_candidato(candidate: MailIngestionCandidate, perfil) -> MailIngestionCandidate:
    """Vuelve a analizar el XML guardado (misma logica que la busqueda) y actualiza estado y datos."""
    if candidate.status not in MailIngestionCandidate.PENDIENTES:
        raise CandidatoNoElegibleError(
            f"Solo se validan documentos pendientes (estado actual: {candidate.status})."
        )
    if not candidate.xml_text:
        raise CandidatoNoElegibleError(
            "El contenido del XML ya no esta guardado: no se puede volver a analizar."
        )
    from apps.empresa.models import Empresa

    empresa = Empresa.get_solo()
    campos = evaluar_xml(
        {"xml_text": candidate.xml_text, "source_filename": candidate.source_filename},
        empresa_nit=empresa.nit if empresa else None,
        sha256=candidate.sha256,
    )
    from apps.facturas.services.revision_manual_service import registrar_si_fecha_dudosa

    registrar_si_fecha_dudosa(campos, xml_text=candidate.xml_text, nombre=candidate.source_filename)
    for campo, valor in campos.items():
        setattr(candidate, campo, valor)
    candidate.acted_by = perfil
    candidate.acted_at = timezone.now()
    candidate.save()
    return candidate


def import_selected_candidates(
    *, run: MailIngestionRun | None, candidate_uuids: list, acted_by=None
) -> dict[str, Any]:
    """
    Importa solo los candidatos elegidos, re-validando en servidor: del cliente
    solo se aceptan los uuid, nunca XML/DTO/totales.

    - Solo se cargan los CARGABLES (validos para la empresa o fallidos recuperables). Los que piden revision, los
      ya resueltos (importados, duplicados, rechazados, retirados) y los ajenos a esta busqueda se informan uno a
      uno como SKIPPED con su motivo; nunca se tratan como exito.
    - select_for_update(skip_locked=True): un doble clic no importa dos veces;
      la segunda peticion salta los candidatos ya tomados.
    - El handler re-parsea el XML (no se le pasa candidate.dto: al pasar por
      JSONField los Decimal quedaron como str y ItemFactura fallaba al multiplicar).
    - La idempotencia fiscal (CUFE) sigue en guardar_desde_dto().
    - La factura creada (o la ya existente) queda vinculada al candidato en la misma transaccion, junto con quien
      la cargo y cuando.
    - Un candidato roto no bloquea al resto (cada uno en su transaccion).
    - `run=None` carga desde la bandeja global (pendientes de cualquier busqueda); con un run, solo los de ese run.
    """
    from apps.facturas.models import Factura
    from services.document_intake import DocumentSource, ProcessingStatus, ReceivedDocument
    from services.document_intake.dispatcher import dispatcher

    counts = {"imported": 0, "duplicates": 0, "errors": 0, "skipped": 0}
    results: list[dict[str, Any]] = []

    def _omitido(candidate_uuid, motivo, status="SKIPPED"):
        counts["skipped"] += 1
        results.append({"candidate_uuid": str(candidate_uuid), "status": status, "error": motivo})

    for candidate_uuid in candidate_uuids:
        try:
            with transaction.atomic():
                alcance = MailIngestionCandidate.objects.select_for_update(skip_locked=True).filter(
                    uuid=candidate_uuid
                )
                if run is not None:
                    alcance = alcance.filter(Q(run=run) | Q(last_seen_run=run))
                candidate = alcance.first()
                if candidate is None:
                    # Tomado por otra peticion en este momento, o ajeno a esta busqueda.
                    _omitido(
                        candidate_uuid,
                        "No esta disponible: otra solicitud lo esta procesando o no es de esta busqueda.",
                    )
                    continue
                if candidate.status not in CANDIDATO_IMPORTABLE:
                    _omitido(
                        candidate_uuid,
                        f"No se puede cargar un documento en estado {candidate.status}.",
                    )
                    continue

                dto = candidate.dto or {}
                document = ReceivedDocument(
                    source=DocumentSource.EMAIL,
                    content=candidate.xml_text.encode("utf-8"),
                    filename=candidate.source_filename or "ubl.xml",
                    mime_type="application/xml",
                    document_type=dto.get("type") or dto.get("document_type") or "",
                    message_id=str(candidate.message_uid) if candidate.message_uid else None,
                    # El usuario eligio cargarlo: tambien se acepta uno de un tercero (sin naturaleza).
                    metadata={"aceptado_por_usuario": True},
                )
                result = dispatcher.dispatch(document)

                candidate.document_processing = DocumentProcessing.objects.create(
                    run=run or candidate.last_seen_run or candidate.run,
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
                if candidate.status in (
                    MailIngestionCandidate.Status.IMPORTED,
                    MailIngestionCandidate.Status.DUPLICATE,
                ):
                    # Vinculo verificable archivo -> factura (por CUFE, la clave fiscal).
                    candidate.factura = (
                        Factura.objects.filter(cufe=candidate.cufe).first()
                        if candidate.cufe
                        else None
                    )
                candidate.acted_by = acted_by
                candidate.acted_at = timezone.now()
                candidate.save(
                    update_fields=[
                        "status",
                        "document_processing",
                        "factura",
                        "acted_by",
                        "acted_at",
                        "updated_at",
                    ]
                )

                results.append(
                    {
                        "candidate_uuid": str(candidate.uuid),
                        "status": candidate.status,
                        "numero": result.metadata.get("numero"),
                        "factura_uuid": str(candidate.factura.uuid)
                        if candidate.factura_id
                        else None,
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


def evaluar_xml(item: dict, *, empresa_nit: str | None, sha256: str) -> dict[str, Any]:
    """
    Campos y estado con que se registra un XML hallado en el buzon (nuevo o al revalidarlo). Una sola fuente para
    la busqueda y para "Validar": nadie mas decide el estado.

    - Ya existe una Factura con ese CUFE -> ALREADY_IMPORTED (con el vinculo a la factura): no es pendiente.
    - Otro archivo ya registrado trae el mismo CUFE (mismo documento con otro contenido o formato) -> DUPLICATE.
    - XML que no se puede analizar -> FAILED (reintentable con "Validar").
    - Valido para la empresa (NIT emisor o receptor) -> READY; tercero o NIT ambiguo -> REQUIRES_REVIEW.
    """
    from datetime import date
    from decimal import Decimal, InvalidOperation

    from apps.facturas.models import Factura
    from apps.facturas.utils.ubl_parser import fast_get_cufe

    St = MailIngestionCandidate.Status
    xml_text = item.get("xml_text") or ""
    base = {"size_bytes": len(xml_text.encode("utf-8")) or None}

    def _duplicado_o_existente(cufe: str | None) -> dict[str, Any] | None:
        if not cufe:
            return None
        existente = Factura.objects.filter(cufe=cufe).first()
        if existente is not None:
            fecha = existente.fecha_emision
            return {
                **base,
                "cufe": cufe,
                "numero": existente.numero,
                "fecha_emision": fecha.date() if hasattr(fecha, "date") else fecha,
                "emisor_razon_social": existente.emisor_razon_social,
                "receptor_razon_social": existente.receptor_razon_social,
                "total": existente.total,
                "factura": existente,
                "status": St.ALREADY_IMPORTED,
                "validation_message": "Ya existe una factura con este CUFE.",
            }
        otro = MailIngestionCandidate.objects.filter(cufe=cufe).exclude(sha256=sha256).first()
        if otro is not None:
            return {
                **base,
                "cufe": cufe,
                "status": St.DUPLICATE,
                "validation_message": (
                    "Mismo CUFE que otro archivo ya registrado "
                    f"({otro.source_filename or otro.numero or otro.uuid}): no se vuelve a presentar."
                ),
            }
        return None

    # Pre-chequeo barato por CUFE: si la factura ya existe no se parsea el XML.
    cufe_rapido = fast_get_cufe(xml_text.encode("utf-8")) if xml_text else None
    previo = _duplicado_o_existente(cufe_rapido)
    if previo:
        return previo

    try:
        metadata = construir_metadata_candidato(item, empresa_nit=empresa_nit)
    except Exception as e:
        # Un XML corrupto queda como FAILED y nunca bloquea el resto del lote.
        return {
            **base,
            "status": St.FAILED,
            "validation_message": f"No se pudo parsear el XML: {e}",
        }

    # El CUFE del DTO puede no ser el que vio el pre-chequeo rapido (formatos raros): se revisa de nuevo.
    previo = _duplicado_o_existente(metadata.get("cufe"))
    if previo:
        return previo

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

    belongs = metadata.get("belongs_to_tenant")
    validation_message = metadata.get("validation_message")
    status = St.READY if belongs is True else St.REQUIRES_REVIEW
    if fecha_emision is None:
        # La fecha de emision solo sale del documento: sin ella no hay READY. Queda para revision manual.
        codigo = (
            "fecha_emision_invalida" if metadata.get("fecha_emision") else "fecha_emision_ausente"
        )
        status = St.REQUIRES_REVIEW
        validation_message = (
            f"{codigo}: el XML no trae una fecha de emision valida. Requiere revision manual."
        )
    return {
        **base,
        "dto": metadata.get("dto") or {},
        "numero": metadata.get("numero"),
        "fecha_emision": fecha_emision,
        "emisor_nit": metadata.get("emisor_nit"),
        "emisor_razon_social": metadata.get("emisor_razon_social"),
        "receptor_nit": metadata.get("receptor_nit"),
        "receptor_razon_social": metadata.get("receptor_razon_social"),
        "total": total,
        "moneda": metadata.get("moneda"),
        "cufe": metadata.get("cufe"),
        "belongs_to_tenant": belongs,
        "validation_message": validation_message,
        # READY solo con pertenencia confirmada y fecha de emision valida; lo demas queda para revision.
        "status": status,
    }
