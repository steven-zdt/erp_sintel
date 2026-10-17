"""
URLconf UNICO de ERP SINTEL.

Reemplaza config/urls_public.py + config/urls_tenant.py de crm_sintel.
Las rutas de vistas HTMX de cada app se agregan aqui a medida que se migran
(PLAN_ACCION_ERP_SINTEL.md, Fase 4); las rutas API viven en config/api_urls.py.
"""

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

from apps.core.views import WorkspaceView, health

urlpatterns = [
    path("", WorkspaceView.as_view(), name="workspace"),
    path("workspace/", WorkspaceView.as_view()),
    path("", include("apps.usuarios.urls")),
    path("admin/", admin.site.urls),
    path("health/", health, name="health"),
    path("ui/empresa/", include("apps.empresa.urls_ui")),
    path("ui/perfil/", include("apps.perfil.urls_ui")),
    path("ui/clientes/", include("apps.clientes.urls", namespace="clientes")),
    path("ui/proveedores/", include("apps.proveedores.urls", namespace="proveedores")),
    path("ui/inventario/", include("apps.inventario.urls", namespace="inventario")),
    path("ui/empleados/", include("apps.empleados.urls", namespace="empleados")),
    path("ui/contabilidad/", include("apps.contabilidad.urls", namespace="contabilidad")),
    path("ui/gastos/", include("apps.gastos.urls", namespace="gastos")),
    path("ui/cotizaciones/", include("apps.cotizaciones.urls", namespace="cotizaciones")),
    path("ui/facturas/", include("apps.facturas.urls", namespace="facturas")),
    path("ui/proyectos/", include("apps.proyectos.urls", namespace="proyectos")),
    path("ui/compras/", include("apps.compras.urls", namespace="compras")),
    path("ui/ventas/", include("apps.ventas.urls", namespace="ventas")),
    path("ui/bancos/", include("apps.bancos.urls", namespace="bancos")),
    path("api/v1/", include(("config.api_urls", "api"), namespace="v1")),
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="api-docs"),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
