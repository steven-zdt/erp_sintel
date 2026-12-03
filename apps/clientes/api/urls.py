"""
URLs de la API de clientes (DRF Router).
"""

import logging

from rest_framework.routers import DefaultRouter

from .pagos import CarteraNotaViewSet, PagoClienteViewSet
from .plantillas import PlantillaClienteViewSet
from .viewsets import CarteraViewSet, ClienteViewSet, ContactoClienteViewSet

logger = logging.getLogger(__name__)

router = DefaultRouter()

# El orden de registro es importante - las rutas mas especificas deben registrarse antes que las genericas.
# Si registramos "" antes que "contactos", DRF intentara interpretar 'contactos' como un UUID.

# Registrar primero la ruta especifica para ContactoCliente y Cartera.
router.register(r"contactos", ContactoClienteViewSet, basename="contacto")
router.register(r"cartera", CarteraViewSet, basename="cartera")
router.register(r"plantillas", PlantillaClienteViewSet, basename="plantillas-cliente")
router.register(r"pagos", PagoClienteViewSet, basename="pago-cliente")
router.register(r"cartera-notas", CarteraNotaViewSet, basename="cartera-nota")

# Registrar con prefijo vacio despues de las rutas especificas.
router.register(r"", ClienteViewSet, basename="cliente")

urlpatterns = router.urls

if urlpatterns:
    logger.debug(
        f"[OK] ClienteViewSet registrado correctamente. URLs generadas: {len(urlpatterns)}"
    )
    for url_pattern in urlpatterns:
        logger.debug(f"  - {url_pattern.pattern} -> {getattr(url_pattern, 'name', 'N/A')}")
else:
    logger.error("[ERROR] ERROR CRITICO: El router de clientes no genero ninguna URL.")
