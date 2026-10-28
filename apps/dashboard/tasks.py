"""
Tareas Celery del Dashboard (programadas en CELERY_BEAT_SCHEDULE de settings).
"""

import logging
from datetime import timedelta
from decimal import Decimal

from celery import shared_task
from django.utils import timezone

logger = logging.getLogger(__name__)


@shared_task(bind=True, max_retries=3)
def crear_snapshot_metricas_diarias(self):
    """Snapshot diario de metricas (2:00 AM). Idempotente por fecha: si ya
    existe el del dia (reintento, ejecucion manual) se actualiza en vez de
    duplicarlo. Recalcula sin cache para no congelar datos de hasta 15 min."""
    try:
        from apps.dashboard.models import SnapshotMetricaDiaria
        from apps.dashboard.services.business_service import DashboardBusinessService

        hoy = timezone.localdate()
        DashboardBusinessService.invalidar_cache()
        metricas, fallos = DashboardBusinessService.calcular_metricas()
        if fallos:
            # No guardar ceros de un widget roto como si fueran el dato del dia: reintenta
            # y, agotados los reintentos, la tarea falla a la vista.
            raise RuntimeError(f"Extractores con error, snapshot omitido: {', '.join(fallos)}")
        proveedores = metricas.proveedores

        snapshot, creado = SnapshotMetricaDiaria.objects.update_or_create(
            fecha=hoy,
            defaults={
                "total_facturas": metricas.facturas.total_facturas,
                "facturas_pendientes": metricas.facturas.facturas_pendientes,
                "facturas_vencidas": metricas.facturas.facturas_vencidas,
                "ingresos_mes": metricas.facturas.ingresos_mes,
                "total_productos": metricas.inventario.total_productos,
                "productos_bajo_stock": metricas.inventario.productos_bajo_stock,
                "valor_inventario": metricas.inventario.valor_inventario,
                "total_empleados": metricas.empleados.total_empleados,
                "empleados_activos": metricas.empleados.empleados_activos,
                "nominas_pendientes": metricas.empleados.nominas_pendientes,
                "total_provedores": proveedores.total_provedores if proveedores else 0,
                "total_gastos": proveedores.total_gastos if proveedores else Decimal("0.00"),
                "cartera_pendiente": proveedores.cartera_pendiente
                if proveedores
                else Decimal("0.00"),
                "generado_por": "celery-beat",
            },
        )
        logger.info("[Dashboard] Snapshot %s (%s)", hoy, "creado" if creado else "actualizado")
        return {"status": "success", "fecha": hoy.isoformat(), "creado": creado}

    except Exception as e:
        logger.error("[Dashboard] Error creando snapshot diario: %s", e, exc_info=True)
        raise self.retry(exc=e, countdown=300) from e


@shared_task(bind=True)
def limpiar_snapshots_antiguos(self, dias=90):
    """Elimina snapshots con mas de `dias` dias (1ro de cada mes, 3:00 AM)."""
    from apps.dashboard.models import SnapshotMetricaDiaria

    fecha_corte = timezone.localdate() - timedelta(days=dias)
    eliminados, _ = SnapshotMetricaDiaria.objects.filter(fecha__lt=fecha_corte).delete()
    logger.info("[Dashboard] Snapshots eliminados: %s", eliminados)
    return {
        "status": "success",
        "registros_eliminados": eliminados,
        "fecha_corte": fecha_corte.isoformat(),
    }


@shared_task(bind=True)
def invalidar_cache_dashboard(self):
    """Invalida el cache de metricas (util tras importaciones masivas)."""
    from apps.dashboard.services.business_service import DashboardBusinessService

    DashboardBusinessService.invalidar_cache()
    return {"status": "success"}
