import logging

from celery import shared_task
from django.db import transaction

from .services import FacturaService

logger = logging.getLogger("facturas.import_batch")

# La limpieza de MailIngestionCandidate (limpiar_candidatos_ingesta_antiguos y
# su broadcast por Celery Beat) vuelve con el maildigester en la Fase 6 (D4).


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
