"""Pago rapido: `CuentasPagarBusinessService.pagar_lote` y `POST cuentas-pagar/pagar-lote/`."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.proveedores.models import CuentasPagar, Proveedor
from apps.proveedores.services.business_service import CuentasPagarBusinessService

pytestmark = pytest.mark.django_db

URL = "/api/v1/proveedores/cuentas-pagar/pagar-lote/"


def _cuenta(proveedor, numero, total="1000.00", pagado="0"):
    hoy = timezone.now().date()
    return CuentasPagar.objects.create(
        proveedor=proveedor,
        numero_factura=numero,
        valor_total=Decimal(total),
        valor_pagado=Decimal(pagado),
        fecha_emision=hoy,
        fecha_vencimiento=hoy + timedelta(days=30),
    )


@pytest.fixture
def cuentas(empresa):
    prov = Proveedor.objects.create(
        razon_social="Proveedor Lote", numero_documento="800111222", tipo_documento="NIT"
    )
    return [
        _cuenta(prov, "L-1"),
        _cuenta(prov, "L-2", pagado="400.00"),
        _cuenta(prov, "L-3", pagado="1000.00"),
    ]


def test_simular_no_escribe_y_cuenta_solo_lo_pendiente(cuentas):
    r = CuentasPagarBusinessService.pagar_lote(aplicar=False)
    assert r["cantidad"] == 2 and r["total"] == Decimal("1600.00") and r["pagadas"] == 0
    assert CuentasPagar.objects.filter(estado_pago="PAGADA").count() == 1


def test_aplicar_salda_todo_y_es_idempotente(cuentas):
    r = CuentasPagarBusinessService.pagar_lote(aplicar=True, observaciones="ya pagadas")
    assert r["pagadas"] == 2 and not r["errores"]
    assert not CuentasPagar.objects.exclude(estado_pago="PAGADA").exists()
    assert CuentasPagarBusinessService.pagar_lote(aplicar=True)["cantidad"] == 0


def test_aplicar_solo_las_pedidas(cuentas):
    r = CuentasPagarBusinessService.pagar_lote(uuids=[cuentas[0].uuid], aplicar=True)
    assert r["pagadas"] == 1
    cuentas[1].refresh_from_db()
    assert cuentas[1].estado_pago == "PARCIAL"


def test_api_simular_aplicar_y_visor_no_escribe(cuentas, api_admin, api_visor):
    r = api_admin.post(URL, {"modo": "simular"}, format="json")
    assert r.status_code == 200 and r.json()["cantidad"] == 2
    assert api_visor.post(URL, {"modo": "aplicar"}, format="json").status_code == 403
    r = api_admin.post(URL, {"modo": "aplicar"}, format="json")
    assert r.status_code == 200 and r.json()["pagadas"] == 2


def test_factura_sin_proveedor_vinculado_se_paga_creando_el_proveedor_por_su_nit(empresa):
    from apps.facturas.models import Factura

    Factura.objects.create(
        numero="FSP-1",
        consecutivo=1,
        fecha_emision=timezone.now(),
        emisor_nit="900123123",
        emisor_razon_social="Emisor Sin Vincular SAS",
        receptor_nit="900000000",
        receptor_razon_social="Empresa Receptora",
        naturaleza="COMPRA",
        total=Decimal("5000.00"),
        payment_due_date=timezone.now().date(),
    )
    r = CuentasPagarBusinessService.pagar_lote(aplicar=True, contabilizar=False)
    assert r["pagadas"] == 1 and not r["errores"], r
    assert Proveedor.objects.filter(numero_documento="900123123").exists()
    assert CuentasPagar.objects.get(numero_factura="FSP-1").estado_pago == "PAGADA"
    assert CuentasPagarBusinessService.pagar_lote(aplicar=False)["cantidad"] == 0
