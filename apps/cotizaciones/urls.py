"""
URLs UI (HTMX) de Cotizaciones, montadas en /ui/cotizaciones/.
Las APIs REST estan en api/urls.py (/api/v1/cotizaciones/).
"""

from django.urls import path

from .ui_views import (
    ConfiguracionCrearOffcanvasView,
    ConfiguracionEditarOffcanvasView,
    ConfiguracionListOffcanvasView,
    ConfiguracionVerOffcanvasView,
    CotizacionDetalleOffcanvasView,
    CotizacionEditorDraftView,
    CotizacionEditorTemplateView,
    CotizacionKpisView,
)

app_name = "cotizaciones"

urlpatterns = [
    # Directorio de Cotizaciones migro a DataTables -- POST /api/v1/cotizaciones/dt/
    # (CotizacionViewSet.dt()), ver docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md.
    path("tabla/", CotizacionKpisView.as_view(), name="ui_kpis_cotizacion"),
    path(
        "editor/<uuid:uuid>/", CotizacionEditorTemplateView.as_view(), name="ui_editor_cotizacion"
    ),
    path("editor/draft/", CotizacionEditorDraftView.as_view(), name="ui_editor_draft"),
    path(
        "partials/configuracion/lista/",
        ConfiguracionListOffcanvasView.as_view(),
        name="ui_list_configuracion",
    ),
    path(
        "partials/configuracion/crear/",
        ConfiguracionCrearOffcanvasView.as_view(),
        name="ui_crear_configuracion",
    ),
    path(
        "partials/configuracion/editar/<uuid:uuid>/",
        ConfiguracionEditarOffcanvasView.as_view(),
        name="ui_editar_configuracion",
    ),
    path(
        "partials/configuracion/ver/<uuid:uuid>/",
        ConfiguracionVerOffcanvasView.as_view(),
        name="ui_ver_configuracion",
    ),
    path(
        "partials/ver/<uuid:uuid>/",
        CotizacionDetalleOffcanvasView.as_view(),
        name="ui_detalle_cotizacion",
    ),
]
