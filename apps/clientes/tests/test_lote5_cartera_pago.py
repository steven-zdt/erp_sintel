"""Lote 5, CL-01/CL-08: el pago de una obligacion de cartera entra solo por abonos."""

import datetime as dt
from decimal import Decimal

import pytest

from apps.clientes.models import Cartera, Cliente

CAR = "/api/v1/clientes/cartera/"
HOY = dt.date.today()


@pytest.fixture
def cliente(db):
    return Cliente.objects.create(
        tipo_persona="NATURAL",
        tipo_documento="CC",
        numero_documento="800600001",
        razon_social="Cliente L5",
        regimen_tributario="ORDINARIO",
    )


@pytest.mark.django_db
def test_alta_con_valor_pagado_se_ignora(api_admin, cliente):
    resp = api_admin.post(
        CAR,
        {
            "cliente": cliente.id,
            "numero_factura": "L5-OB1",
            "fecha_emision": str(HOY),
            "fecha_vencimiento": str(HOY + dt.timedelta(days=30)),
            "valor_total": "1000",
            "valor_pagado": "1000",
        },
        format="json",
    )
    assert resp.status_code == 201, resp.content
    cartera = Cartera.objects.get(numero_factura="L5-OB1")
    assert cartera.valor_pagado == 0
    assert cartera.estado_pago == "SIN_PAGO"
    assert cartera.saldo == Decimal("1000")


@pytest.mark.django_db
def test_abono_si_registra_el_pago(api_admin, cliente):
    cartera = Cartera.objects.create(
        cliente=cliente,
        numero_factura="L5-OB2",
        fecha_emision=HOY,
        fecha_vencimiento=HOY + dt.timedelta(days=30),
        valor_total=Decimal("1000"),
    )
    resp = api_admin.post(f"{CAR}{cartera.uuid}/registrar-abono/", {"monto": "400"}, format="json")
    assert resp.status_code == 200, resp.content
    cartera.refresh_from_db()
    assert cartera.valor_pagado == Decimal("400")
    assert cartera.estado_pago == "PARCIAL"
