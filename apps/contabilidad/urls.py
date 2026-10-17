"""
URLs de UI para la app contabilidad.

WARNING: v3.5: UI URLs para HTMX y templates.
"""

from django.urls import path

from apps.contabilidad.api.viewsets import (
    AsientoContableViewSet,
    CuentaContableViewSet,
    PeriodoContableViewSet,
)

app_name = "contabilidad"

urlpatterns = [
    # Cuentas contables
    path(
        "cuentas/",
        CuentaContableViewSet.as_view({"get": "list", "post": "create"}),
        name="cuenta-list",
    ),
    # Asientos contables
    path(
        "asientos/",
        AsientoContableViewSet.as_view({"get": "list", "post": "create"}),
        name="asiento-list",
    ),
    # Periodos contables
    path(
        "periodos/",
        PeriodoContableViewSet.as_view({"get": "list", "post": "create"}),
        name="periodo-list",
    ),
    # Cuentas, Asientos, Periodos, Retenciones y Plantillas migraron a
    # DataTables -- POST /api/v1/contabilidad/{cuentas-contables,
    # asientos-contables,periodos-contables,retenciones,plantillas-contables}/dt/,
    # ver docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md.
    # CuentaContableTable/AsientoContableTable/PeriodoContableTable/
    # RetencionTable/PlantillaContableTable (django-tables2) retirados junto
    # con sus TableView.
    # Reportes
    path("reportes/", AsientoContableViewSet.as_view({"get": "reporte_page"}), name="reporte-page"),
]
