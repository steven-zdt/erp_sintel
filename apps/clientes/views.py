"""
Vista HTML server-rendered (HTMX) para los KPIs del listado de Clientes.

El listado en si (tabla) lo sirve POST /api/v1/clientes/dt/
(ClienteViewSet.dt()) + DataTables JS. No reemplaza la API DRF
(apps/clientes/api/viewsets.py), que sigue viva para crear/editar/eliminar
y para consumidores API-first.
"""

from django.contrib.auth.mixins import LoginRequiredMixin
from django.views.generic import TemplateView

from apps.clientes.services.selectors import ClienteSelector


class ClienteKpisView(LoginRequiredMixin, TemplateView):
    template_name = "clientes/partials/kpis_clientes.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["kpis"] = ClienteSelector.get_kpis()
        context["por_cobrar"] = ClienteSelector.get_por_cobrar()
        return context
