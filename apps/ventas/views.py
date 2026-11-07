"""
Vista HTML server-rendered (HTMX) para los KPIs del listado de Ventas.

El listado en si (tabla) lo sirve POST /api/v1/ventas/dt/ (VentaViewSet.dt)
+ DataTables JS -- ver docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md
(gate visual cerrado, django-tables2/VentaTable retirados). Esta vista NO
reemplaza la API DRF (apps/ventas/api/viewsets.py), que sigue viva
para crear/editar/anular y para consumidores API-first.
"""

import datetime as dt
from decimal import Decimal

from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import Count, Sum
from django.views.generic import TemplateView

from apps.core.ejercicios import aplicar_ejercicio, fecha_referencia
from apps.ventas.models import Venta

MESES = (
    "enero",
    "febrero",
    "marzo",
    "abril",
    "mayo",
    "junio",
    "julio",
    "agosto",
    "septiembre",
    "octubre",
    "noviembre",
    "diciembre",
)


def _monto_mes(anio: int, mes: int) -> Decimal:
    """Ventas no anuladas emitidas en el mes (mismo criterio que el monto total)."""
    return aplicar_ejercicio(
        Venta.objects.exclude(estado=Venta.Estado.ANULADA), "fecha_emision"
    ).filter(fecha_emision__year=anio, fecha_emision__month=mes).aggregate(t=Sum("total_neto"))[
        "t"
    ] or Decimal("0")


class VentaKpisView(LoginRequiredMixin, TemplateView):
    template_name = "ventas/partials/kpis_ventas.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Las tarjetas muestran el panorama completo: no dependen de los filtros de la tabla.
        por_estado = {
            e: {"n": n, "monto": m or Decimal("0")}
            for e, n, m in aplicar_ejercicio(Venta.objects.all(), "fecha_emision")
            .order_by()
            .values_list("estado")
            .annotate(n=Count("id"), m=Sum("total_neto"))
        }
        vacio = {"n": 0, "monto": Decimal("0")}
        context["facturadas"] = por_estado.get(Venta.Estado.FACTURADA_DIAN, vacio)
        context["borradores"] = por_estado.get(Venta.Estado.BORRADOR, vacio)
        context["anuladas"] = por_estado.get(Venta.Estado.ANULADA, vacio)
        context["total_ventas"] = sum(v["n"] for v in por_estado.values())

        hoy = fecha_referencia()
        mes_anterior = (hoy.replace(day=1) - dt.timedelta(days=1)).replace(day=1)
        actual = _monto_mes(hoy.year, hoy.month)
        anterior = _monto_mes(mes_anterior.year, mes_anterior.month)
        context["mes_nombre"] = MESES[hoy.month - 1]
        context["mes_monto"] = actual
        context["mes_anterior_nombre"] = MESES[mes_anterior.month - 1]
        context["mes_variacion"] = round((actual - anterior) / anterior * 100) if anterior else None
        return context
