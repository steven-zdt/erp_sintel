"""
Vista HTML server-rendered (HTMX) para los KPIs del listado de Ordenes de
Compra. Ambas grillas ("Ordenes de Compra" y "Plantillas de Numeracion")
migraron a DataTables -- POST /api/v1/compras/{dt,plantillas/dt}/
(OrdenCompraViewSet.dt()/PlantillaOrdenCompraViewSet.dt()) + DataTables JS,
ver docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md. Solo queda
OrdenCompraKpisView (KPIs de "Ordenes de Compra").

No reemplaza la API DRF (apps/compras/api/viewsets.py), que sigue
viva para crear/editar/cambiar-estado y para consumidores API-first.
"""

import datetime as dt
from decimal import Decimal

from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import Count, Q, Sum
from django.views.generic import TemplateView

from apps.compras.services.selectors import OrdenCompraSelector
from apps.core.ejercicios import fecha_referencia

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

# Una orden "cuenta como compra" desde que se aprueba; un borrador o una pendiente aun no
# comprometen dinero, y una anulada nunca.
ESTADOS_COMPROMETIDOS = ("APROBADA", "PARCIAL", "RECIBIDA")


class OrdenCompraKpisView(LoginRequiredMixin, TemplateView):
    template_name = "compras/partials/kpis_compras.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Mismo queryset que OrdenCompraViewSet.dt()/get_qs_list() para la grilla real: las
        # tarjetas muestran el panorama completo, sin depender de los filtros de la tabla.
        qs = OrdenCompraSelector.get_list()

        agregados = qs.aggregate(
            borrador_n=Count("id", filter=Q(estado="BORRADOR")),
            borrador_monto=Sum("total", filter=Q(estado="BORRADOR")),
            pendiente_n=Count("id", filter=Q(estado="PENDIENTE")),
            pendiente_monto=Sum("total", filter=Q(estado="PENDIENTE")),
            aprobada_n=Count("id", filter=Q(estado="APROBADA")),
            aprobada_monto=Sum("total", filter=Q(estado="APROBADA")),
            parcial_n=Count("id", filter=Q(estado="PARCIAL")),
            parcial_monto=Sum("total", filter=Q(estado="PARCIAL")),
            recibida_n=Count("id", filter=Q(estado="RECIBIDA")),
            recibida_monto=Sum("total", filter=Q(estado="RECIBIDA")),
            total=Count("id"),
        )
        cero = Decimal("0")
        context["total_ordenes"] = agregados["total"]
        for clave in ("borrador", "pendiente", "aprobada", "parcial", "recibida"):
            context[clave] = {
                "n": agregados[f"{clave}_n"],
                "monto": agregados[f"{clave}_monto"] or cero,
            }

        hoy = fecha_referencia()
        mes_anterior = (hoy.replace(day=1) - dt.timedelta(days=1)).replace(day=1)

        def comprado(fecha):
            return (
                qs.filter(
                    estado__in=ESTADOS_COMPROMETIDOS,
                    fecha__year=fecha.year,
                    fecha__month=fecha.month,
                ).aggregate(t=Sum("total"))["t"]
                or cero
            )

        actual, anterior = comprado(hoy), comprado(mes_anterior)
        context["mes_nombre"] = MESES[hoy.month - 1]
        context["mes_monto"] = actual
        context["mes_anterior_nombre"] = MESES[mes_anterior.month - 1]
        context["mes_variacion"] = round((actual - anterior) / anterior * 100) if anterior else None
        return context
