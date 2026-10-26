"""Tareas Celery de la app empresa."""

from celery import shared_task


@shared_task(name="apps.empresa.tasks.sincronizar_rut_task", ignore_result=True)
def sincronizar_rut_task(sync_id: str) -> None:
    """Sincronizacion posterior al RUT de la empresa (pasos en paralelo; ver services/sincronizacion.py)."""
    from apps.empresa.services import sincronizacion

    sincronizacion.ejecutar(sync_id)
