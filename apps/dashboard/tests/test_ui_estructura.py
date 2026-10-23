"""Contrato plantilla <-> JS del Dashboard: el script pinta en estos contenedores por id."""

import pytest

pytestmark = pytest.mark.django_db

CONTENEDORES = (
    "dashboard-saludo",
    "dashboard-empresa-info",
    "dashboard-timestamp",
    "btn-refresh-dashboard",
    "dashboard-error",
    "dashboard-atencion",
    "dashboard-mes",
    "widget-facturas",
    "widget-clientes",
    "widget-proveedores",
    "widget-gastos",
    "widget-inventario",
    "widget-empleados",
    "widget-proyectos",
    "table-kpis-sede",
    "sede-filtro-inicio",
    "sede-filtro-fin",
    "btn-filtrar-sede",
    "centro-aprobaciones-section",
)


def _inicio(client, usuario):
    client.force_login(usuario)
    resp = client.get("/")
    assert resp.status_code == 200
    return resp.content.decode()


def test_el_dashboard_trae_todos_los_contenedores_que_pinta_el_script(client, usuario_admin):
    html = _inicio(client, usuario_admin)

    faltan = [i for i in CONTENEDORES if f'id="{i}"' not in html]

    assert faltan == []


def test_el_saludo_lleva_el_nombre_del_usuario(client, usuario_admin):
    usuario_admin.first_name = "Marcela"
    usuario_admin.save()

    html = _inicio(client, usuario_admin)

    assert 'data-nombre="Marcela"' in html
