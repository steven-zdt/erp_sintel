import logging

from rest_framework.routers import DefaultRouter

from .notas_credito import NotaCreditoVentaViewSet
from .plantillas import PlantillaVentaViewSet
from .viewsets import ResolucionFacturacionViewSet, VentaViewSet

logger = logging.getLogger(__name__)

router = DefaultRouter()
router.register(r"resoluciones", ResolucionFacturacionViewSet, basename="resolucion-facturacion")
# Antes que la raiz: "" captura cualquier segmento como detalle de venta.
router.register(r"plantillas", PlantillaVentaViewSet, basename="venta-plantillas")
router.register(r"notas-credito", NotaCreditoVentaViewSet, basename="venta-notas-credito")
router.register(r"", VentaViewSet, basename="venta")

urlpatterns = router.urls

if urlpatterns:
    logger.debug("[OK] Ventas URLs registradas: %s", len(urlpatterns))
