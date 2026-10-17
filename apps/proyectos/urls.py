"""
URLs UI (HTMX) de Proyectos, montadas en /ui/proyectos/.
Las APIs REST estan en api/urls.py (/api/v1/proyectos/), incluido el
gestor-offcanvas y el listado (POST /api/v1/proyectos/dt/).
"""

from django.urls import path

from apps.proyectos.views import ProyectoKpisView, TareaCortaTableView

app_name = "proyectos"

urlpatterns = [
    # KPIs del listado (HTMX) -- la tabla la sirve POST /api/v1/proyectos/dt/
    # + DataTables JS, ver docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md
    path("tabla/", ProyectoKpisView.as_view(), name="proyecto-tabla"),
    # Idem para el panel "Nueva Tarea" (tareas cortas) -- reemplaza la
    # inicializacion de Tabulator en nueva_tarea_list.js
    path("tareas-cortas/tabla/", TareaCortaTableView.as_view(), name="tarea-corta-tabla"),
]
