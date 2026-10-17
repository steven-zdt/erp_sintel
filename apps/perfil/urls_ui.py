"""Rutas UI (fragmentos HTMX) de perfil, montadas en /ui/perfil/."""

from django.urls import path

from apps.perfil.views import PerfilTableView

app_name = "perfil_ui"

urlpatterns = [
    path("tabla/", PerfilTableView.as_view(), name="perfil-tabla"),
]
