import pytest


@pytest.mark.django_db
def test_kpis_ventas_incluye_resumen_de_pago_de_facturas(client, usuario_admin):
    """Opcion B de AUDITORIA_DOMINIOS_FACTURACION.md: el panel de KPIs de Ventas
    muestra (solo lectura) el estado de pago que ya calcula Facturas, para no
    tener que mirar 2 pantallas distintas."""
    client.force_login(usuario_admin)

    resp = client.get("/ui/ventas/tabla/")

    assert resp.status_code == 200
    body = resp.content.decode("utf-8")
    assert "vt-resumen-no_pagada-cantidad" in body
    assert "vt-resumen-pago_parcial-valor" in body
    assert "vt-resumen-pagada-cantidad" in body
