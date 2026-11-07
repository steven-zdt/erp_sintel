"""
Rutas API v1 centralizadas (/api/v1/...).

Cada app registra sus ViewSets en este router a medida que se migra
(PLAN_ACCION_ERP_SINTEL.md, Fase 2/4). Lookup por UUID en todos los ViewSets.
"""

from django.urls import include, path
from rest_framework_simplejwt.views import (
    TokenObtainPairView,
    TokenRefreshView,
    TokenVerifyView,
)

from apps.approvals.api.mis_solicitudes import MisSolicitudesView

urlpatterns = [
    path("auth/token/", TokenObtainPairView.as_view(), name="token_obtain_pair"),
    path("auth/token/refresh/", TokenRefreshView.as_view(), name="token_refresh"),
    path("auth/token/verify/", TokenVerifyView.as_view(), name="token_verify"),
    path("empresas/", include("apps.empresa.api.urls")),
    path("perfil/", include("apps.perfil.api.urls")),
    path("clientes/", include("apps.clientes.api.urls")),
    path("proveedores/", include("apps.proveedores.api.urls")),
    path("inventario/", include("apps.inventario.api.urls")),
    path("empleados/", include("apps.empleados.api.urls")),
    path("contabilidad/", include("apps.contabilidad.api.urls")),
    path("gastos/", include("apps.gastos.api.urls")),
    path("cotizaciones/", include("apps.cotizaciones.api.urls")),
    path("facturas/", include("apps.facturas.api.urls")),
    path("proyectos/", include("apps.proyectos.api.urls")),
    # Antes de "compras/": su router de prefijo vacio leeria "requisiciones"
    # como el uuid de una OrdenCompra.
    path("compras/requisiciones/", include("apps.compras.requisiciones.api.urls")),
    path("compras/", include("apps.compras.api.urls")),
    path("ventas/", include("apps.ventas.api.urls")),
    path("bancos/", include("apps.bancos.api.urls")),
    # Centro de Aprobaciones: el codigo vive en apps.approvals (dueno del
    # dominio), montado bajo dashboard/ por ser su unica UI.
    path("dashboard/mis-solicitudes/", MisSolicitudesView.as_view(), name="mis-solicitudes"),
    path("dashboard/aprobaciones/", include("apps.approvals.api.urls")),
    path("dashboard/", include("apps.dashboard.api.urls")),
    path("reporting/", include("services.reporting.api.urls")),
    # Servicio RUT Digest (lectura del RUT en PDF con OCR); PLAN_RUT_DIGEST.md
    path("documentos/rut/", include("apps.core.api.rut_urls")),
    path("core/", include("apps.core.api.ejercicio_urls")),
]
