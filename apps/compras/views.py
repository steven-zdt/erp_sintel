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

from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import Count, Q, Sum
from django.views.generic import TemplateView

from apps.compras.services.selectors import OrdenCompraSelector


class OrdenCompraKpisView(LoginRequiredMixin, TemplateView):
    template_name = "compras/partials/kpis_compras.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Mismo queryset que OrdenCompraViewSet.dt()/get_qs_list() para la
        # grilla real -- los KPIs reflejan el mismo conjunto de filas. Un
        # unico aggregate() con Count/Sum condicionados (Fase 3 de
        # PLAN_OPTIMIZACION_COMPRAS...).
        agregados = OrdenCompraSelector.get_list().aggregate(
            total_ordenes=Count("id"),
            monto_total=Sum("total", filter=~Q(estado="ANULADA")),
            aprobadas=Count("id", filter=Q(estado="APROBADA") | Q(estado="RECIBIDA")),
            pendientes=Count("id", filter=Q(estado="PENDIENTE")),
        )
        context["kpi_total_ordenes"] = agregados["total_ordenes"]
        context["kpi_monto_total"] = agregados["monto_total"] or 0
        context["kpi_aprobadas"] = agregados["aprobadas"]
        context["kpi_pendientes"] = agregados["pendientes"]
        return context
