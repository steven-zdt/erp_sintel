import logging

from celery import shared_task
from django.db import transaction

from .services import FacturaService

logger = logging.getLogger("facturas.import_batch")


@shared_task(name="apps.facturas.tasks.limpiar_candidatos_ingesta_antiguos")
def limpiar_candidatos_ingesta_antiguos(dias: int = 7) -> dict:
    """
    Libera el CONTENIDO (xml_text/dto) de los archivos de correo ya resueltos hace mas de `dias` dias.

    MailIngestionCandidate es el registro duradero de deduplicacion: la fila (huella sha256, CUFE, correo de origen,
    estado, factura vinculada) NUNCA se borra, porque es lo que impide que un archivo importado, duplicado,
    rechazado o retirado vuelva a aparecer como pendiente. Solo se vacia el XML pesado de lo resuelto; los
    pendientes no se tocan. Nunca toca Factura ni MailIngestionRun.
    """
    from datetime import timedelta

    from django.utils import timezone

    from apps.facturas.models import MailIngestionCandidate

    St = MailIngestionCandidate.Status
    resueltos = [
        St.IMPORTED,
        St.DUPLICATE,
        St.ALREADY_IMPORTED,
        St.IGNORED,
        St.REJECTED,
        St.UNSUPPORTED_FORMAT,
    ]
    purgados = (
        MailIngestionCandidate.objects.filter(
            status__in=resueltos, updated_at__lt=timezone.now() - timedelta(days=dias)
        )
        .exclude(xml_text="", dto={})
        .update(xml_text="", dto={})
    )
    logger.info("limpiar_candidatos_ingesta_antiguos", extra={"purgados": purgados, "dias": dias})
    return {"purgados": purgados}


@shared_task(bind=True, max_retries=3, default_retry_delay=60)
def procesar_factura_xml_task(self, xml_content, usuario_id):
    """
    Procesa una factura XML UBL 2.1 de forma asíncrona.
    """
    try:
        with transaction.atomic():
            FacturaService.crear_desde_xml(xml_content, usuario_id)
    except Exception as exc:
        self.retry(exc=exc)


@shared_task(name="apps.facturas.tasks.validate_import_batch_task")
def validate_import_batch_task(batch_uuid: str) -> dict:
    """
    PLAN_FACTURAS_IMPORTACION_LISTADOS_DIAN LOOP 9: delega validate_batch()
    a Celery para lotes grandes (> FACTURA_IMPORT_LIST_ASYNC_THRESHOLD filas)
    en vez de bloquear la request HTTP.

    El progreso se consulta via GET /api/v1/facturas/import-list/{uuid}/
    (FacturaImportBatch.status/rows_* -- no requiere un task_id separado).
    """
    from apps.facturas.models import FacturaImportBatch
    from apps.facturas.services.import_batch_business_service import (
        FacturaImportBusinessService,
    )

    try:
        batch = FacturaImportBatch.objects.get(uuid=batch_uuid)
        FacturaImportBusinessService.validate_batch(batch)
        return {"batch_uuid": batch_uuid, "status": batch.status}
    except Exception:
        logger.exception("validate_import_batch_task_error", extra={"batch_uuid": batch_uuid})
        raise


@shared_task(name="apps.facturas.tasks.commit_import_batch_task")
def commit_import_batch_task(batch_uuid: str) -> dict:
    """LOOP 9: version asincrona de commit_batch() para lotes grandes."""
    from apps.facturas.models import FacturaImportBatch
    from apps.facturas.services.import_batch_business_service import (
        FacturaImportBusinessService,
    )

    try:
        batch = FacturaImportBatch.objects.get(uuid=batch_uuid)
        FacturaImportBusinessService.commit_batch(batch)
        return {"batch_uuid": batch_uuid, "status": batch.status}
    except Exception:
        logger.exception("commit_import_batch_task_error", extra={"batch_uuid": batch_uuid})
        raise
