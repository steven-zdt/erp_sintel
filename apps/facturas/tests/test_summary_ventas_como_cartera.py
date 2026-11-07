"""G3-02 (auditoria UI/UX): el resumen de pago de las VENTAS en `/api/v1/facturas/summary/` (tarjetas
de Facturas y de Ventas) sale de la misma base que Cartera: saldo real de lo pendiente (no el total
de la factura) y sin notas credito (una NC nunca es deuda)."""

import datetime as dt
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.clientes.models import Cartera, Cliente
from apps.clientes.services.selectors import CarteraSelector
from apps.facturas.models import Factura

pytestmark = pytest.mark.django_db

D = Decimal


@pytest.fixture
def cliente():
    return Cliente.objects.create(
        tipo_persona="NATURAL",
        tipo_documento="CC",
        numero_documento="820000001",
        razon_social="Cliente Resumen",
        regimen_tributario="ORDINARIO",
    )


def _venta(cliente, numero, total, *, tipo="FE", estado_pago="NO_PAGADA"):
    return Factura.objects.create(
        numero=numero,
        consecutivo=int("".join(c for c in numero if c.isdigit())),
        naturaleza="VENTA",
        tipo=tipo,
        estado="ACEPTADA",
        estado_pago=estado_pago,
        emisor_nit="900000001",
        emisor_razon_social="Emisor",
        receptor_nit=cliente.numero_documento,
        receptor_razon_social=cliente.razon_social,
        cliente_uuid=cliente.uuid,
        fecha_emision=timezone.now(),
        payment_due_date=dt.date.today() + dt.timedelta(days=10),
        subtotal=D(total),
        total=D(total),
    )


def _cartera(factura, cliente, pagado):
    return Cartera.objects.create(
        cliente=cliente,
        numero_factura=factura.numero,
        factura_uuid=factura.uuid,
        fecha_emision=dt.date.today(),
        fecha_vencimiento=factura.payment_due_date,
        valor_total=factura.total,
        valor_pagado=D(pagado),
    )


def test_ventas_usan_saldo_real_y_no_cuentan_la_nota_credito(api_admin, cliente):
    _venta(cliente, "FV1", "1000.00")  # sin pago
    parcial = _venta(cliente, "FV2", "2000.00", estado_pago="PAGO_PARCIAL")
    _cartera(parcial, cliente, "1500.00")  # saldo 500
    pagada = _venta(cliente, "FV3", "3000.00", estado_pago="PAGADA")
    _cartera(pagada, cliente, "3000.00")
    nc = _venta(cliente, "NC4", "700.00", tipo="NC")  # una NC no es deuda
    _cartera(nc, cliente, "0")

    resp = api_admin.get("/api/v1/facturas/summary/")

    assert resp.status_code == 200, resp.content
    ventas = resp.json()["ventas"]
    estados = ventas["por_estado_pago"]
    assert estados["NO_PAGADA"] == {"cantidad": 1, "valor": "1000.00"}
    assert estados["PAGO_PARCIAL"] == {"cantidad": 1, "valor": "500.00"}  # saldo, no el total
    assert estados["PAGADA"] == {"cantidad": 1, "valor": "3000.00"}
    assert ventas["saldo_pendiente"] == "1500.00"


def test_saldo_pendiente_de_facturas_coincide_con_cartera(api_admin, cliente):
    _venta(cliente, "FV10", "1000.00")
    parcial = _venta(cliente, "FV11", "2000.00", estado_pago="PAGO_PARCIAL")
    _cartera(parcial, cliente, "1200.00")
    _venta(cliente, "NC12", "900.00", tipo="NC")

    resumen = api_admin.get("/api/v1/facturas/summary/").json()["ventas"]
    kpis = CarteraSelector.get_cartera_kpis_facturas_venta()

    assert D(resumen["saldo_pendiente"]) == D(kpis["pendiente_monto"]) == D("1800.00")
