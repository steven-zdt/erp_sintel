import logging

from django.conf import settings
from django.urls import path
from rest_framework.routers import DefaultRouter

from .views_correlacion import (
    CorrelacionDiscrepanciasExportarView,
    CorrelacionDiscrepanciasView,
    CorrelacionEjecutarView,
    CorrelacionPropuestaViewSet,
    CorrelacionReporteView,
)
from .views_correlacion_egresos import (
    CorrelacionEgresosEjecutarView,
    PropuestaPagoProveedorViewSet,
)

logger = logging.getLogger(__name__)

try:
    from .viewsets import (
        CuentaBancariaViewSet,
        ExtractoBancarioViewSet,
        MovimientoBancarioAplicacionViewSet,
        SincronizacionBancariaViewSet,
        SoportePagoCorreoViewSet,
        TransaccionBancariaViewSet,
    )
except ImportError as e:
    logger.error(
        f"ERROR: No se pudo importar ViewSets en api/urls.py de bancos: {e}", exc_info=True
    )
    raise

router = DefaultRouter()
router.register(r"cuentas", CuentaBancariaViewSet, basename="bancos-cuentas")
router.register(r"extractos", ExtractoBancarioViewSet, basename="bancos-extractos")
router.register(r"transacciones", TransaccionBancariaViewSet, basename="bancos-transacciones")
router.register(
    r"aplicaciones", MovimientoBancarioAplicacionViewSet, basename="bancos-aplicaciones"
)

router.register(
    r"sincronizaciones", SincronizacionBancariaViewSet, basename="bancos-sincronizaciones"
)

router.register(r"soportes-pago", SoportePagoCorreoViewSet, basename="bancos-soportes-pago")
router.register(
    r"correlacion-pagos/propuestas",
    CorrelacionPropuestaViewSet,
    basename="bancos-correlacion-propuestas",
)
router.register(
    r"correlacion-egresos/propuestas",
    PropuestaPagoProveedorViewSet,
    basename="bancos-correlacion-egresos-propuestas",
)

urlpatterns = [
    path(
        "correlacion-pagos/reporte/",
        CorrelacionReporteView.as_view(),
        name="bancos-correlacion-reporte",
    ),
    path(
        "correlacion-pagos/ejecutar/",
        CorrelacionEjecutarView.as_view(),
        name="bancos-correlacion-ejecutar",
    ),
    path(
        "correlacion-pagos/discrepancias/",
        CorrelacionDiscrepanciasView.as_view(),
        name="bancos-correlacion-discrepancias",
    ),
    path(
        "correlacion-pagos/discrepancias/exportar/",
        CorrelacionDiscrepanciasExportarView.as_view(),
        name="bancos-correlacion-discrepancias-exportar",
    ),
    path(
        "correlacion-egresos/ejecutar/",
        CorrelacionEgresosEjecutarView.as_view(),
        name="bancos-correlacion-egresos-ejecutar",
    ),
    *router.urls,
]

if settings.DEBUG:
    logger.debug(f"URLs de bancos registradas: {[str(url.pattern) for url in router.urls]}")
