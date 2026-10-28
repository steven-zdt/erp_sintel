"""
Extractor de Empleados para Dashboard v3.9.5 — datos reales.
Pull Model: usa NominaSummarySelector + EmpleadoSelector, no importa models.py.
"""

import logging
from decimal import Decimal

from apps.dashboard.services.dtos import WidgetEmpleadosDTO
from apps.dashboard.services.extractores._fallos import registrar_fallo

_ZERO = Decimal("0.00")
logger = logging.getLogger(__name__)


class EmpleadosExtractor:
    @staticmethod
    def extraer_metricas() -> WidgetEmpleadosDTO:
        try:
            from apps.empleados.services.selectors import (
                NominaSummarySelector,
            )

            summary = NominaSummarySelector.get_summary()

            total_empleados = summary.get("total_empleados", 0)
            empleados_activos = summary.get("empleados_activos", 0)
            con_devengo = summary.get("empleados_con_devengo", 0)
            total_nomina_mes = Decimal(str(summary.get("total_nomina_mes", "0") or "0"))

            # Empleados activos sin nómina registrada este mes (empleados distintos:
            # con quincenas hay varios devengos por empleado)
            nominas_pendientes = max(0, empleados_activos - con_devengo)

            return WidgetEmpleadosDTO(
                total_empleados=total_empleados,
                empleados_activos=empleados_activos,
                nominas_pendientes=nominas_pendientes,
                **{"total_nómina_mes": total_nomina_mes},
            )

        except Exception:
            logger.exception("EmpleadosExtractor: fallo calculando metricas")
            registrar_fallo("empleados")
            return WidgetEmpleadosDTO(0, 0, 0, _ZERO)
