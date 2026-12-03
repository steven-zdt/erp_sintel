"""
URLs de la API de proveedores (DRF Router) v3.5.

Alineado con arquitectura API-First.
Se incluye en config/api_urls.py bajo /api/v1/proveedores/
"""

import logging

from rest_framework.routers import DefaultRouter

from .caja_menor import (
    EgresoCajaMenorViewSet,
    FondoCajaMenorViewSet,
    ReposicionCajaMenorViewSet,
)
from .pagos import PagoProveedorViewSet, SolicitudPagoProveedorViewSet
from .plantillas import PlantillaProveedorViewSet
from .viewsets import CuentasPagarViewSet, ProveedorViewSet, RepresentanteViewSet

logger = logging.getLogger(__name__)

router = DefaultRouter()

# ORDEN CRITICO: los prefijos con nombre ANTES del prefijo vacio ""
# El router de DRF evalua en orden — si "" va primero, "cuentas-por-pagar"
# se interpreta como UUID del ProveedorViewSet y lanza ValidationError.

# Sub-modulo Cuentas por Pagar
router.register(r"cuentas-pagar", CuentasPagarViewSet, basename="cuentas-pagar")

# Caja Menor (D-P7): fondos mensuales y sus egresos
router.register(r"caja-menor/fondos", FondoCajaMenorViewSet, basename="caja-menor-fondo")
router.register(r"caja-menor/egresos", EgresoCajaMenorViewSet, basename="caja-menor-egreso")
router.register(
    r"caja-menor/reposiciones", ReposicionCajaMenorViewSet, basename="caja-menor-reposicion"
)

# Pagos y solicitudes de pago (consulta y eliminacion)
router.register(r"pagos", PagoProveedorViewSet, basename="pagos-proveedor")
router.register(r"solicitudes-pago", SolicitudPagoProveedorViewSet, basename="solicitudes-pago")

# Sub-modulo Representantes (v3.17.0)
# Endpoint: /api/v1/proveedores/representantes/ + filtro ?proveedor_uuid=...
router.register(r"representantes", RepresentanteViewSet, basename="representante")

# Plantillas de gobernanza por tipo de persona (reglas editables)
router.register(r"plantillas", PlantillaProveedorViewSet, basename="plantillas-proveedor")

# ViewSet principal de proveedores — SIEMPRE AL FINAL con prefijo vacio
router.register(r"", ProveedorViewSet, basename="proveedor")

urlpatterns = router.urls

if urlpatterns:
    logger.debug(
        "OK: ProveedorViewSet + CuentasPagarViewSet (CxP) + RepresentanteViewSet (v3.17.0) registrados. URLs: %d",
        len(urlpatterns),
    )
else:
    logger.error("ERROR CRITICO: El router de proveedores no genero URLs. Verifique ViewSets.")
