"""
URLs UI (HTMX) de Compras, montadas en /ui/compras/.
Las APIs REST estan en api/urls.py (/api/v1/compras/) y
requisiciones/api/urls.py (/api/v1/compras/requisiciones/).
"""

from django.urls import path

from .views import OrdenCompraKpisView

app_name = "compras"

urlpatterns = [
    # KPIs del listado (HTMX) -- la tabla la sirve POST /api/v1/compras/dt/
    # + DataTables JS, ver docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md
    path("tabla/", OrdenCompraKpisView.as_view(), name="tabla"),
]
