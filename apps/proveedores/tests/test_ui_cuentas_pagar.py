"""Cuentas por Pagar: conteos de las tarjetas y panel de pago."""

import datetime as dt
from decimal import Decimal

import pytest

from apps.proveedores.models import CuentasPagar, Proveedor
from apps.proveedores.services.selectors import CuentasPagarSelector

pytestmark = pytest.mark.django_db

HOY = dt.date.today()
OFF = "/api/v1/proveedores/cuentas-pagar/render-offcanvas/"


@pytest.fixture
def proveedor():
    return Proveedor.objects.create(
        tipo_persona="JURIDICA",
        tipo_documento="NIT",
        numero_documento="850000001",
        razon_social="Proveedor CxP UI",
        regimen_tributario="ORDINARIO",
    )


def _cuenta(proveedor, numero, total, pagado, dias):
    return CuentasPagar.objects.create(
        proveedor=proveedor,
        numero_factura=numero,
        fecha_emision=HOY - dt.timedelta(days=60),
        fecha_vencimiento=HOY + dt.timedelta(days=dias),
        valor_total=Decimal(total),
        valor_pagado=Decimal(pagado),
    )


def test_el_resumen_separa_sin_pago_parcial_pagadas_y_vencidas(proveedor):
    _cuenta(proveedor, "C-1", "1000000", "0", -10)  # sin pago, vencida
    _cuenta(proveedor, "C-2", "500000", "0", 10)  # sin pago, vigente
    _cuenta(proveedor, "C-3", "800000", "300000", 5)  # parcial
    _cuenta(proveedor, "C-4", "900000", "900000", -40)  # pagada: no es deuda ni vencida

    resumen = CuentasPagarSelector.resumen_por_empresa()

    assert resumen["sin_pago_count"] == 2
    assert resumen["parcial_count"] == 1
    assert resumen["facturas_pagadas_count"] == 1
    assert resumen["facturas_pendientes_count"] == 3
    assert resumen["deuda_total_pendiente"] == Decimal(
        "2000000.00"
    )  # 1.000.000 + 500.000 + 500.000
    assert resumen["deuda_vencida"] == Decimal("1000000.00")
    assert resumen["facturas_vencidas_count"] == 1


def test_el_panel_de_pago_ofrece_pagar_todo_con_el_saldo_exacto(api_admin, proveedor):
    cuenta = _cuenta(proveedor, "C-5", "3600000", "0", 3)

    resp = api_admin.get(f"{OFF}?uuid={cuenta.uuid}")

    assert resp.status_code == 200
    html = resp.content.decode()
    assert 'id="btn-pagar-todo-cxp"' in html
    # El valor va con punto: un <input type=number> rechaza la coma decimal localizada.
    assert 'data-saldo="3600000.00"' in html
    assert 'max="3600000.00"' in html


def test_el_panel_de_una_deuda_saldada_no_ofrece_pagar(api_admin, proveedor):
    cuenta = _cuenta(proveedor, "C-6", "700000", "700000", -2)

    html = api_admin.get(f"{OFF}?uuid={cuenta.uuid}").content.decode()

    assert "btn-pagar-todo-cxp" not in html
    assert "saldada" in html


def test_el_modo_ver_es_solo_lectura(api_admin, proveedor):
    cuenta = _cuenta(proveedor, "C-7", "400000", "0", 5)

    html = api_admin.get(f"{OFF}?uuid={cuenta.uuid}&modo=ver").content.decode()

    assert "btn-pagar-todo-cxp" not in html
    assert "Solo lectura" in html
