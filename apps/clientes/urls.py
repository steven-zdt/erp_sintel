"""
URLs de UI para la app clientes.
"""

from django.urls import path

from apps.clientes.views import ClienteKpisView

app_name = "clientes"

urlpatterns = [
    # KPIs del listado (HTMX) -- la tabla la sirve POST /api/v1/clientes/dt/
    # + DataTables JS, ver docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md
    path("tabla/", ClienteKpisView.as_view(), name="cliente-tabla"),
]
