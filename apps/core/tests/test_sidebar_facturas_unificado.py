import re

import pytest


@pytest.mark.django_db
def test_sidebar_tiene_un_solo_link_de_facturas_junto_a_cartera_y_cuentas_pagar(
    client, usuario_admin
):
    """Auditoria 2026-11-01 (AUDITORIA_DOMINIOS_FACTURACION.md): antes el sidebar tenia 2 links
    ("Facturas de Compra"/"Facturas de Venta") que abrian el mismo modulo, y Cartera/Cuentas por
    pagar quedaban lejos de Facturas. Ahora es 1 solo link "Facturas", con Cartera y Cuentas por
    pagar justo despues (son proyecciones de solo lectura de la misma Factura)."""
    client.force_login(usuario_admin)

    resp = client.get("/")

    assert resp.status_code == 200
    body = resp.content.decode("utf-8")

    # El sidebar es <ul id="nav">...</ul>; se acota ahi porque Compras tiene su propia
    # sub-pestana interna "Facturas de Compra" (vista de solo lectura, ver compras_list.html)
    # que es un feature distinto y no debe confundirse con el link del sidebar.
    inicio = body.index('id="nav"')
    fin = body.index("</ul>", inicio)
    nav = body[inicio:fin]

    assert "Facturas de Compra" not in nav
    assert "Facturas de Venta" not in nav
    assert nav.count('data-tab="facturas"') == 1

    orden = [m.group(1) for m in re.finditer(r'data-tab="([a-z-]+)"', nav)]
    assert orden.index("facturas") < orden.index("cartera") < orden.index("cuentas-pagar")
