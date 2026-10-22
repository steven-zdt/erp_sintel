"""
URLs de UI para la app gastos.

WARNING: v3.5: UI URLs para HTMX y templates.
- Las APIs estan en api/urls.py (DRF)
- Estas URLs son para cargar offcanvas y partials HTML
"""

from django.urls import path

from apps.gastos.views import GastoKpisView

app_name = "gastos"

urlpatterns = [
    # KPIs del listado "Gastos" (HTMX) -- la tabla la sirve POST
    # /api/v1/gastos/dt/ + DataTables JS, ver
    # docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md
    path("tabla-documentos/", GastoKpisView.as_view(), name="documentos-tabla"),
    # "Resoluciones DIAN" migro a DataTables -- POST
    # /api/v1/gastos/resoluciones/dt/ (ResolucionDIANViewSet.dt()).
    # ResolucionDIANTable/ResolucionDIANTableView (django-tables2) retirados.
]
