"""
Extractor de Facturas para Dashboard v3.9.5 — datos reales.
Pull Model: usa FacturaSelectors, no importa models.py directamente.
"""

import logging
from decimal import Decimal

from django.db.models import Sum
from django.utils import timezone

from apps.dashboard.services.dtos import WidgetFacturasDTO
from apps.dashboard.services.extractores._fallos import registrar_fallo

_ZERO = Decimal("0.00")
logger = logging.getLogger(__name__)


class FacturasExtractor:
    @staticmethod
    def extraer_metricas() -> WidgetFacturasDTO:
        try:
            from apps.core.corte_saldos import fecha_corte_saldos_iniciales
            from apps.facturas.services.selectors import FacturaSelectors

            # ERP SINTEL (paso 13): solo VENTA. En el CRM el widget no filtraba
            # naturaleza -- las facturas de COMPRA sumaban en "ingresos del mes"
            # y en pendientes/vencidas de cobro (SedesExtractor ya filtraba VENTA).
            qs = FacturaSelectors.qs_list().filter(
                estado="ACEPTADA",
                naturaleza="VENTA",
                fecha_emision__date__gt=fecha_corte_saldos_iniciales(),
            )
            total_facturas = qs.count()

            # Pendientes = no pagadas completamente
            facturas_pendientes = qs.filter(estado_pago__in=["NO_PAGADA", "PAGO_PARCIAL"]).count()

            # Vencidas = fecha de vencimiento pasada y sin pagar
            hoy = timezone.localdate()
            facturas_vencidas = qs.filter(
                fecha_vencimiento__lt=hoy, estado_pago__in=["NO_PAGADA", "PAGO_PARCIAL"]
            ).count()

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
