"""
Rutas API de empresa, montadas en /api/v1/empresas/ (config/api_urls.py).

Las rutas especificas (sedes/, areas/) se registran ANTES de la ruta vacia.
"""

from django.urls import path
from rest_framework.routers import DefaultRouter

from apps.empresa.api.viewsets import (
    AreaViewSet,
    EmpresaViewSet,
    SedeViewSet,
    actividades_lookup,
    form_metadata,
)

router = DefaultRouter()
router.register(r"sedes", SedeViewSet, basename="sedes")
router.register(r"areas", AreaViewSet, basename="areas")
router.register(r"", EmpresaViewSet, basename="empresas")

urlpatterns = [
    path("form-metadata/", form_metadata, name="empresa-form-metadata"),
    path("actividades-lookup/", actividades_lookup, name="empresa-actividades-lookup"),
    *router.urls,
]
