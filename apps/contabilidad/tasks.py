"""
Tareas Celery para la app contabilidad (v3.5, single-tenant).
"""

import logging

from celery import shared_task
from django.conf import settings
from django.core.cache import cache

from apps.contabilidad.services.business_service import ContabilidadBusinessService
from apps.empresa.models import Empresa

logger = logging.getLogger(__name__)


@shared_task(
    name="apps.contabilidad.tasks.ejecutar_integracion_contable_task",
    bind=True,
    max_retries=3,
    default_retry_delay=60,
)
def ejecutar_integracion_contable_task(self):
    """
    Ejecuta el proceso ETL contable completo (Modelo Pull): sincroniza los
    documentos de las apps origen instaladas hacia el Libro Mayor.
    """
    logger.info("[CELERY:CONTABILIDAD] Iniciando integracion [retry=%s]", self.request.retries)
    if not settings.CONTABILIDAD_CONTABILIZACION_AUTOMATICA:
        msg = (
            "Contabilizacion automatica desactivada: los asientos se generan desde el flujo manual."
        )
        logger.info("[CELERY:CONTABILIDAD] %s", msg)
        return {"status": "skipped", "message": msg}
    try:
        if not Empresa.objects.exists():
            msg = "No se encontro empresa configurada"
            logger.error("[CELERY:CONTABILIDAD] %s", msg)
            return {"status": "error", "message": msg}

        # Una corrida a la vez: la que coincida se reintenta sola por la periodica.
        if not cache.add("contabilidad:integracion-en-curso", 1, timeout=600):
            return {"status": "skipped", "message": "Ya hay una integracion en curso."}
        try:
            servicio = ContabilidadBusinessService()
            depurados = servicio.depurar_asientos_sin_documento()
            resumen = servicio.ejecutar_integracion_completa()
            resumen["depurados"] = depurados
        finally:
            cache.delete("contabilidad:integracion-en-curso")
        logger.info("[CELERY:CONTABILIDAD] Integracion exitosa. Resumen: %s", resumen)
        return {"status": "success", "resumen": resumen}
    except Exception as e:
        logger.error(
            "[CELERY:CONTABILIDAD] Fallo en tarea [retry=%s/%s]: %s",
            self.request.retries,
            self.max_retries,
            e,
            exc_info=True,
        )
        if self.request.retries >= self.max_retries:
            # En crm_sintel se registraba en FailedTenantTask (schema public);
            # aqui queda en el log de error para revision manual.
            return {"status": "failed", "message": str(e)}
        raise self.retry(exc=e) from e
