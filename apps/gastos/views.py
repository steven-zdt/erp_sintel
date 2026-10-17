"""
Vistas HTML server-rendered para los listados de gastos.

Ambas grillas ("Gastos"/Documentos Soporte y "Resoluciones DIAN") migraron a
DataTables -- POST /api/v1/gastos/dt/ (GastoViewSet.dt()) y POST
/api/v1/gastos/resoluciones/dt/ (ResolucionDIANViewSet.dt()) + DataTables JS,
ver docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md. DocumentoSoporteTable/
DocumentoSoporteTableView y ResolucionDIANTable/ResolucionDIANTableView
(django-tables2) retirados. Solo queda GastoKpisView (KPIs de "Gastos").
"""

from django.contrib.auth.mixins import LoginRequiredMixin
from django.views.generic import TemplateView

from apps.gastos.services.selectors import DocumentoSelector


class GastoKpisView(LoginRequiredMixin, TemplateView):
    """Renderiza los KPIs de Documentos Soporte (pestaña "Gastos")."""

    template_name = "gastos/partials/kpis_gastos.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        qs = DocumentoSelector.get_list()
        total = qs.count()
        anulados = qs.filter(anulado=True).count()
        context["resumen"] = DocumentoSelector.get_summary()
        context["total_documentos"] = total
        context["total_anulados"] = anulados
        context["total_activos"] = total - anulados
        return context
