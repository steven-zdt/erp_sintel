"""
Extractor de Proyectos para Dashboard v3.9.5 — datos reales.
Pull Model: usa qs_list de proyectos. No importa models.py directamente.
Modelo Proyecto usa: fase_actual y estado_tarea (no campo 'estado').
"""

import logging

from django.utils import timezone

from apps.dashboard.services.dtos import WidgetProyectosDTO
from apps.dashboard.services.extractores._fallos import registrar_fallo

logger = logging.getLogger(__name__)


class ProyectosExtractor:
    @staticmethod
    def extraer_metricas() -> WidgetProyectosDTO:
        try:
            from apps.proyectos.services.selectors import qs_list

            qs = qs_list()
            total_proyectos = qs.count()

            # Activos = estado_tarea no finalizado (FASES no tiene COMPLETADO ni CANCELADO)
            proyectos_activos = qs.exclude(estado_tarea="COMPLETADO").count()

            # Tareas en progreso/pendientes (campo estado_tarea en Proyecto)
            tareas_pendientes = qs.filter(estado_tarea__in=["PENDIENTE", "EN_PROCESO"]).count()

            # Proyectos con fecha fin estimada vencida y aún activos
            hoy = timezone.localdate()
            tareas_vencidas = qs.filter(
                fecha_fin_estimada__lt=hoy,
                estado_tarea__in=["PENDIENTE", "EN_PROCESO"],
            ).count()

            return WidgetProyectosDTO(
                total_proyectos=total_proyectos,
                proyectos_activos=proyectos_activos,
                tareas_pendientes=tareas_pendientes,
                tareas_vencidas=tareas_vencidas,
            )

        except Exception:
            logger.exception("ProyectosExtractor: fallo calculando metricas")
            registrar_fallo("proyectos")
            return WidgetProyectosDTO(0, 0, 0, 0)
