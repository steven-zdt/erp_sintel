"""
Vista HTML server-rendered (HTMX) para los KPIs del listado de Proyectos.
El listado en si (tabla) migro a DataTables -- POST /api/v1/proyectos/dt/
(ProyectoViewSet.dt()) + DataTables JS, ver
docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md (ProyectoTable/
ProyectoTableView django-tables2 retirados).

No reemplaza la API DRF (apps/proyectos/api/viewsets.py), que sigue
viva para crear/editar/eliminar y para consumidores API-first.
"""

from django.contrib.auth.mixins import LoginRequiredMixin
from django.views.generic import TemplateView
from django_tables2 import SingleTableView

from apps.proyectos.services import selectors
from apps.proyectos.services.selectors import TareaCortaSelector
from apps.proyectos.tables import TareaCortaTable


class ProyectoKpisView(LoginRequiredMixin, TemplateView):
    template_name = "proyectos/partials/kpis_proyectos.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["kpis"] = selectors.kpis_list()
        return context


class TareaCortaTableView(LoginRequiredMixin, SingleTableView):
    """Renderiza el panel "Nueva Tarea" (tareas cortas embebidas en Proyectos)."""

    table_class = TareaCortaTable
    template_name = "proyectos/partials/tabla_tareas_cortas.html"
    table_pagination = False

    def get_queryset(self):
        empleado_uuid = (self.request.GET.get("empleado") or "").strip() or None
        estado = (self.request.GET.get("estado") or "").strip() or None
        search = (self.request.GET.get("q") or "").strip() or None
        return TareaCortaSelector.qs_por_empleado(
            empleado_uuid=empleado_uuid,
            estado=estado,
            search=search,
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        qs = self.object_list
        rows = [] if isinstance(qs, list) else list(qs.values_list("estado", flat=True))
        context["kpi_total"] = len(rows)
        context["kpi_proceso"] = rows.count("EN_PROCESO")
        context["kpi_completada"] = rows.count("COMPLETADA")
        context["kpi_pendiente"] = rows.count("PENDIENTE")
        return context
