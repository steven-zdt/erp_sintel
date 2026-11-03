import pytest


@pytest.mark.django_db
def test_kpis_compras_incluye_resumen_de_pago_de_facturas(client, usuario_admin):
    """Opcion B de AUDITORIA_DOMINIOS_FACTURACION.md: el panel de KPIs de Compras
    muestra (solo lectura) el estado de pago que ya calcula Facturas, para no
    tener que mirar 2 pantallas distintas."""
    client.force_login(usuario_admin)

    resp = client.get("/ui/compras/tabla/")

    assert resp.status_code == 200
    body = resp.content.decode("utf-8")
    assert "cp-resumen-no_pagada-cantidad" in body
    assert "cp-resumen-pago_parcial-valor" in body
    assert "cp-resumen-pagada-cantidad" in body
