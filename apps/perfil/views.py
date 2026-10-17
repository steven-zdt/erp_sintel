"""Tabla server-rendered (django-tables2 + HTMX) del listado de perfiles."""

from django.contrib.auth.mixins import LoginRequiredMixin
from django_tables2 import SingleTableView

from apps.perfil.api.permissions import get_available_actions
from apps.perfil.services.selectors import PerfilSelector
from apps.perfil.tables import PerfilTable


class PerfilTableView(LoginRequiredMixin, SingleTableView):
    table_class = PerfilTable
    template_name = "perfil/partials/tabla_perfiles.html"

    def get_queryset(self):
        search = (self.request.GET.get("q") or "").strip() or None
        return PerfilSelector.get_list(search=search)

    def get_table_kwargs(self):
        kwargs = super().get_table_kwargs()
        kwargs["requestor_actions"] = get_available_actions(self.request.user)
        kwargs["requestor_user_id"] = self.request.user.pk
        return kwargs
