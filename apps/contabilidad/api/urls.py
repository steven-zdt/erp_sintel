"""
URLs de API para la app contabilidad.

Arquitectura API-First:
- Todas las rutas están bajo /api/v1/contabilidad/
- Usa routers de DRF para generar endpoints automáticamente
- Referencia: https://www.django-rest-framework.org/api-guide/routers/

WARNING: v2.61: Alineado con sistema de rutas de Core API
- Rutas directas: /api/v1/contabilidad/ (desde config/api_urls.py)
"""

from rest_framework.routers import DefaultRouter

from apps.contabilidad.api.activos import ActivoContableViewSet
from apps.contabilidad.api.soportes import SoporteContableViewSet
from apps.contabilidad.api.viewsets import (
    AsientoContableViewSet,
    CatalogoMaestroNIIFViewSet,
    ConfiguracionRetencionesViewSet,
    CuentaContableViewSet,
    DocumentosPendientesViewSet,
    LibroDiarioViewSet,
    MovimientoContableViewSet,
    PeriodoContableViewSet,
    PlantillaContableViewSet,
    RetencionViewSet,
    TipoComprobanteViewSet,
)

# Router para esta app
# WARNING: v2.37: trailing_slash=True unificado (debe coincidir con frontend)
router = DefaultRouter(trailing_slash=True)

# Registrar ViewSets
router.register(r"cuentas-contables", CuentaContableViewSet, basename="cuenta-contable")
router.register(r"asientos-contables", AsientoContableViewSet, basename="asiento-contable")
router.register(r"movimientos-contables", MovimientoContableViewSet, basename="movimiento-contable")
router.register(r"periodos-contables", PeriodoContableViewSet, basename="periodo-contable")
router.register(r"catalogo-niif", CatalogoMaestroNIIFViewSet, basename="catalogo-niif")
router.register(r"tipos-comprobante", TipoComprobanteViewSet, basename="tipo-comprobante")
router.register(r"pendientes", DocumentosPendientesViewSet, basename="pendientes")
router.register(r"libro-diario", LibroDiarioViewSet, basename="libro-diario")
router.register(r"retenciones", RetencionViewSet, basename="retenciones")
router.register(
    r"configuraciones-retenciones",
    ConfiguracionRetencionesViewSet,
    basename="configuraciones-retenciones",
)
router.register(r"plantillas-contables", PlantillaContableViewSet, basename="plantilla-contable")
router.register(r"soportes-contables", SoporteContableViewSet, basename="soporte-contable")
router.register(r"activos-fijos", ActivoContableViewSet, basename="activo-contable")


# URLs generadas por el router
urlpatterns = router.urls
