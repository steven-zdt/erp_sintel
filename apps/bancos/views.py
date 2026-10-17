"""
Vista HTML server-rendered (HTMX) para los KPIs de conciliacion de
Extractos Bancarios (BAN-09). Cuentas Bancarias y Extractos Bancarios
migraron a DataTables (ver docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md)
-- las tablas las sirven POST /api/v1/bancos/{cuentas,extractos}/dt/
(CuentaBancariaViewSet.dt()/ExtractoBancarioViewSet.dt()) + DataTables JS.

No reemplaza la API DRF (apps/bancos/api/viewsets.py), que sigue
viva para crear/editar/procesar/eliminar y para consumidores API-first.
"""

from django.contrib.auth.mixins import LoginRequiredMixin
from django.views.generic import TemplateView

from apps.bancos.services.selectors import ExtractoBancarioKpiSelector


class ExtractoBancarioKpisView(LoginRequiredMixin, TemplateView):
    """BAN-09: KPI de conciliacion global (todas las cuentas/extractos),
    mostrado en la cabecera del tab Extractos."""

    template_name = "bancos/partials/kpis_extractos.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["kpis"] = ExtractoBancarioKpiSelector.get_kpis_empresa()
        return context
