"""Rutas UI (fragmentos HTMX) de empresa, montadas en /ui/empresa/."""

from django.urls import path

from apps.empresa.views import (
    AreaTableView,
    EmpresaTableView,
    MailInboxConfigTableView,
    SedeTableView,
)

app_name = "empresa_ui"

urlpatterns = [
    path("sedes/tabla/", SedeTableView.as_view(), name="sede-tabla"),
    path("areas/tabla/", AreaTableView.as_view(), name="area-tabla"),
    path("empresa/tabla/", EmpresaTableView.as_view(), name="empresa-tabla"),
    path(
        "mailinboxconfig/tabla/", MailInboxConfigTableView.as_view(), name="mailinboxconfig-tabla"
    ),
]
