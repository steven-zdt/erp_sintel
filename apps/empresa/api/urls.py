"""
Rutas API de empresa, montadas en /api/v1/empresas/ (config/api_urls.py).

Las rutas especificas (sedes/, areas/, mail-inbox-config/) se registran ANTES
de la ruta vacia.
"""

from django.urls import path
from rest_framework.routers import DefaultRouter

from apps.empresa.api.certificado_views import CertificadoExistenciaViewSet
from apps.empresa.api.datos_f2593_views import DatoContadorF2593ViewSet
from apps.empresa.api.declaraciones_views import DeclaracionDianViewSet
from apps.empresa.api.obligaciones_muisca_views import ObligacionDianViewSet
from apps.empresa.api.viewsets import (
    AreaViewSet,
    EmpresaViewSet,
    MailInboxConfigViewSet,
    SedeViewSet,
    actividades_lookup,
    form_metadata,
)

router = DefaultRouter()
router.register(r"sedes", SedeViewSet, basename="sedes")
router.register(r"areas", AreaViewSet, basename="areas")
router.register(r"mail-inbox-config", MailInboxConfigViewSet, basename="mail-inbox-config")
router.register(
    r"certificados-existencia", CertificadoExistenciaViewSet, basename="certificados-existencia"
)
router.register(r"declaraciones-dian", DeclaracionDianViewSet, basename="declaraciones-dian")
router.register(r"datos-f2593", DatoContadorF2593ViewSet, basename="datos-f2593")
router.register(r"obligaciones-muisca", ObligacionDianViewSet, basename="obligaciones-muisca")
router.register(r"", EmpresaViewSet, basename="empresas")

urlpatterns = [
    path("form-metadata/", form_metadata, name="empresa-form-metadata"),
    path("actividades-lookup/", actividades_lookup, name="empresa-actividades-lookup"),
    *router.urls,
]
