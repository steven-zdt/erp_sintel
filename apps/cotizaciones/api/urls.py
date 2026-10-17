"""
URLs de API para cotizaciones v2.62.0 - SINTEL FSD
"""

from rest_framework.routers import DefaultRouter

from ..configuracion.viewsets import ConfiguracionCotizacionViewSet
from .viewsets import CotizacionItemViewSet, CotizacionViewSet, ProductoViewSet, ServicioViewSet

# Router DRF (APIs REST)
router = DefaultRouter()
router.register(
    r"configuracion", ConfiguracionCotizacionViewSet, basename="configuracion-cotizacion"
)
router.register(r"items", CotizacionItemViewSet, basename="cotizacion-item")
router.register(r"productos", ProductoViewSet, basename="producto")
router.register(r"servicios", ServicioViewSet, basename="servicio")
router.register(r"", CotizacionViewSet, basename="cotizacion")

# URLs API REST
api_urlpatterns = router.urls

urlpatterns = api_urlpatterns
