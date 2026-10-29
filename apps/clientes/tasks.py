import logging

from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task(name="apps.clientes.tasks.sincronizar_cartera_vencida")
def sincronizar_cartera_vencida() -> dict:
    """Registra en Cartera las facturas de venta que ya pasaron su plazo de pago (diaria)."""
    from apps.clientes.services.business_service import CarteraBusinessService

    resultado = CarteraBusinessService.sincronizar_facturas_vencidas()
    logger.info("cartera.sincronizar_vencidas %s", resultado)
    return resultado
