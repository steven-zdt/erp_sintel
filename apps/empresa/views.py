"""
Vistas HTML server-rendered (django-tables2 + HTMX) de Empresa, Sede, Area y
MailInboxConfig.

Reutilizan los mismos selectores que la API DRF.
"""

from django.contrib.auth.mixins import LoginRequiredMixin
from django_tables2 import SingleTableView

from apps.empresa.services.selectors import (
    AreaSelector,
    EmpresaSelector,
    MailInboxConfigSelector,
    SedeSelector,
)
from apps.empresa.tables import AreaTable, EmpresaTable, MailInboxConfigTable, SedeTable


class _TablaBase(LoginRequiredMixin, SingleTableView):
    table_pagination = {"per_page": 20}
    selector = None

    def get_queryset(self):
        search = (self.request.GET.get("q") or "").strip() or None
        return self.selector.get_list(search=search)


class SedeTableView(_TablaBase):
    table_class = SedeTable
    template_name = "empresa/partials/tabla_sedes.html"
    selector = SedeSelector


class AreaTableView(_TablaBase):
    table_class = AreaTable
    template_name = "empresa/partials/tabla_areas.html"
    selector = AreaSelector


class EmpresaTableView(_TablaBase):
    table_class = EmpresaTable
    template_name = "empresa/partials/tabla_empresa.html"
    selector = EmpresaSelector


class MailInboxConfigTableView(_TablaBase):
    table_class = MailInboxConfigTable
    template_name = "empresa/partials/tabla_mailinboxconfig.html"
    selector = MailInboxConfigSelector
