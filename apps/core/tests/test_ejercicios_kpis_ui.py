"""Tarjetas de Ventas, Compras y Gastos: el "mes" sale del periodo de trabajo, no de hoy."""

import pytest
from django.test import override_settings

pytestmark = pytest.mark.django_db

TARJETAS = ("/ui/ventas/tabla/", "/ui/compras/tabla/", "/ui/gastos/tabla-documentos/")


@override_settings(EJERCICIO_FILTRAR_LISTADOS=True)
@pytest.mark.parametrize("url", TARJETAS)
def test_tarjetas_de_2025_hablan_de_diciembre_no_del_mes_actual(client, usuario_admin, url):
    client.force_login(usuario_admin)
    r = client.get(f"{url}?ejercicio=2025")
    assert r.status_code == 200
    assert r.context["mes_nombre"] == "diciembre"
    assert r.context["mes_anterior_nombre"] == "noviembre"


@override_settings(EJERCICIO_FILTRAR_LISTADOS=True)
def test_tarjetas_de_ventas_no_cuentan_ventas_de_otro_ejercicio(client, usuario_admin):
    """Con el filtro activo, el panorama de Ventas de 2025 no incluye lo de 2026."""
    from decimal import Decimal

    from apps.clientes.models import Cliente
    from apps.ventas.models import Venta

    cliente = Cliente.objects.create(
        razon_social="CLI KPI", tipo_documento="NIT", numero_documento="900111222"
    )
    for fecha, estado in (("2025-05-10", "FACTURADA_DIAN"), ("2026-05-10", "FACTURADA_DIAN")):
        Venta.objects.create(
            cliente=cliente,
            fecha_emision=fecha,
            estado=estado,
            total_neto=Decimal("1000.00"),
            numero_factura=f"KPI-{fecha}",
        )
    client.force_login(usuario_admin)
    assert client.get("/ui/ventas/tabla/?ejercicio=2025").context["facturadas"]["n"] == 1
    assert client.get("/ui/ventas/tabla/?ejercicio=2026").context["facturadas"]["n"] == 1
    assert client.get("/ui/ventas/tabla/?ejercicio=todos").context["facturadas"]["n"] == 2
