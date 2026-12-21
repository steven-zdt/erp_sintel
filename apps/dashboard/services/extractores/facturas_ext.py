"""
Extractor de Facturas para Dashboard v3.9.5 — datos reales.
Pull Model: usa FacturaSelectors, no importa models.py directamente.
"""

import logging
from decimal import Decimal

from django.db.models import Sum

from apps.dashboard.services.dtos import WidgetFacturasDTO
from apps.dashboard.services.extractores._fallos import registrar_fallo

_ZERO = Decimal("0.00")
logger = logging.getLogger(__name__)


class FacturasExtractor:
    @staticmethod
    def extraer_metricas() -> WidgetFacturasDTO:
        try:
            from apps.core.ejercicios import aplicar_ejercicio, fecha_referencia
            from apps.facturas.services.selectors import FacturaSelectors

            # ERP SINTEL (paso 13): solo VENTA. En el CRM el widget no filtraba
            # naturaleza -- las facturas de COMPRA sumaban en "ingresos del mes"
            # y en pendientes/vencidas de cobro (SedesExtractor ya filtraba VENTA).
            qs = aplicar_ejercicio(
                FacturaSelectors.qs_list().filter(estado="ACEPTADA", naturaleza="VENTA"),
                "fecha_emision",
                sin_contexto="corte",
            )
            # Auditoria UX 2026-12-20: total, pendientes y vencidas salen del mismo calculo que
            # usa Cartera (CarteraSelector.get_cartera_kpis_facturas_venta). Antes el Dashboard
            # contaba con Factura.estado_pago y Factura.fecha_vencimiento, que los abonos no
            # actualizan y que casi siempre llega vacia: mostraba 35 pendientes y 0 vencidas
            # mientras Cartera mostraba 11 y 10.
            from apps.clientes.services.selectors import CarteraSelector

            kpis = CarteraSelector.get_cartera_kpis_facturas_venta()
            total_facturas = kpis["total_count"]
            facturas_pendientes = kpis["pendiente_count"]
            facturas_vencidas = kpis["vencidas_count"]
            hoy = fecha_referencia()

            # Ingresos del mes actual (facturas ACEPTADA emitidas este mes)
            inicio_mes = hoy.replace(day=1)
            ingresos_mes = (
                qs.filter(fecha_emision__date__gte=inicio_mes).aggregate(t=Sum("total"))["t"]
                or _ZERO
            )

            ingresos_promedio = ingresos_mes / max(total_facturas, 1)

            return WidgetFacturasDTO(
                total_facturas=total_facturas,
                facturas_pendientes=facturas_pendientes,
                facturas_vencidas=facturas_vencidas,
                ingresos_mes=Decimal(str(ingresos_mes)).quantize(Decimal("0.01")),
                ingresos_promedio=Decimal(str(ingresos_promedio)).quantize(Decimal("0.01")),
            )

        except Exception:
            logger.exception("FacturasExtractor: fallo calculando metricas")
            registrar_fallo("facturas")
            return WidgetFacturasDTO(0, 0, 0, _ZERO, _ZERO)
