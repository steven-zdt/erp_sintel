import logging

from celery import shared_task
from django.db import transaction

from .services import FacturaService

logger = logging.getLogger("facturas.import_batch")


@shared_task(name="apps.facturas.tasks.limpiar_candidatos_ingesta_antiguos")
def limpiar_candidatos_ingesta_antiguos(dias: int = 7) -> dict:
    """
    Borra MailIngestionCandidate de runs terminados hace mas de `dias` dias (Celery Beat).

    Los candidatos guardan xml_text/dto completos: no deben acumularse una vez
    revisados. Nunca toca Factura ni MailIngestionRun. En el CRM era una tarea
    por tenant mas un broadcast; aqui es una sola.
    """
    from datetime import timedelta

    from django.utils import timezone

    from apps.facturas.models import MailIngestionCandidate, MailIngestionRun

    terminales = [
        MailIngestionRun.Status.READY_FOR_REVIEW,
        MailIngestionRun.Status.SUCCESS,
        MailIngestionRun.Status.PARTIAL_SUCCESS,
        MailIngestionRun.Status.FAILED,
        MailIngestionRun.Status.CANCELED,
    ]
    eliminados, _ = MailIngestionCandidate.objects.filter(
        run__status__in=terminales,
        run__finished_at__lt=timezone.now() - timedelta(days=dias),
    ).delete()
    logger.info(
        "limpiar_candidatos_ingesta_antiguos", extra={"eliminados": eliminados, "dias": dias}
    )
    return {"eliminados": eliminados}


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
