"""
URLs de UI para la app proveedores.

WARNING: v3.5: UI URLs para HTMX y templates.
"""

from django.urls import path

from apps.proveedores.api.viewsets import ProveedorViewSet

app_name = "proveedores"

urlpatterns = [
    # Lista de proveedores (UI)
    path("", ProveedorViewSet.as_view({"get": "list", "post": "create"}), name="proveedor-list"),
    # Directorio de Proveedores y Cuentas por Pagar migraron a DataTables --
    # POST /api/v1/proveedores/{dt,cuentas-pagar/dt}/, ver
    # docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md. ProveedorTable/
    # ProveedorTableView y CuentasPagarTable/CuentasPagarTableView
    # (django-tables2) retirados.
    path(
        "gestor-offcanvas/",
        ProveedorViewSet.as_view({"get": "gestor_offcanvas"}),
        name="proveedor-gestor-offcanvas",
    ),
]
