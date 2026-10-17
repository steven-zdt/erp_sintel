"""
URLs UI (HTMX) de Bancos, montadas en /ui/bancos/.
Las APIs REST estan en api/urls.py (/api/v1/bancos/).
"""

from django.urls import path

from apps.bancos.views import ExtractoBancarioKpisView

app_name = "bancos"

urlpatterns = [
    # Cuentas y Extractos migraron a DataTables -- POST
    # /api/v1/bancos/{cuentas,extractos}/dt/, ver
    # docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md. KPIs de
    # conciliacion de Extractos (BAN-09) siguen server-rendered via HTMX.
    path("extractos/tabla/", ExtractoBancarioKpisView.as_view(), name="extracto-tabla"),
]
