"""Cartera: monto vencido en las tarjetas y panel de pago."""

from datetime import date, timedelta
from decimal import Decimal

import pytest

from apps.clientes.models import Cliente
from apps.empresa.models import Empresa
from apps.facturas.models import Factura

pytestmark = pytest.mark.django_db

KPIS = "/api/v1/clientes/cartera/kpis/"
ABONO = "/api/v1/clientes/cartera/render-offcanvas/abono-factura/"


@pytest.fixture
def cliente():
    return Cliente.objects.create(
        tipo_persona="JURIDICA",
        tipo_documento="NIT",
        numero_documento="900888777",
        razon_social="Cliente Cartera UI",
        regimen_tributario="ORDINARIO",
        activo=True,
    )


def _factura(cliente, numero, consecutivo, estado, dias, total):
    empresa = Empresa.objects.first()
    return Factura.objects.create(
        numero=numero,
        consecutivo=consecutivo,
        naturaleza=Factura.Naturaleza.VENTA,
        estado_pago=estado,
        emisor_nit=empresa.nit,
        emisor_razon_social=empresa.razon_social,
        receptor_nit=cliente.numero_documento,
        receptor_razon_social=cliente.razon_social,
        cliente_uuid=cliente.uuid,
        fecha_emision="2026-01-15T12:00:00Z",
        payment_due_date=date.today() + timedelta(days=dias),
        subtotal=Decimal(total),
        total=Decimal(total),
    )


def test_los_kpis_suman_el_dinero_de_las_facturas_vencidas(api_admin, empresa, cliente):
    NP, PP, PG = (
        Factura.EstadoPago.NO_PAGADA,
        Factura.EstadoPago.PAGO_PARCIAL,
        Factura.EstadoPago.PAGADA,
    )
    _factura(cliente, "UI-1", 1, NP, -5, "500000.00")  # vencida
    _factura(cliente, "UI-2", 2, PP, -2, "300000.00")  # vencida (parcial)
    _factura(cliente, "UI-3", 3, NP, 10, "200000.00")  # vigente: no cuenta
    _factura(cliente, "UI-4", 4, PG, -30, "900000.00")  # pagada: nunca vencida

    data = api_admin.get(KPIS).json()

    assert data["vencidas_count"] == 2
    assert Decimal(data["vencido_monto"]) == Decimal("800000.00")


def test_sin_facturas_vencidas_el_monto_vencido_es_cero(api_admin, empresa):
    assert Decimal(api_admin.get(KPIS).json()["vencido_monto"]) == Decimal("0")


def test_el_panel_de_pago_ofrece_cobrar_todo_con_el_saldo_exacto(api_admin, empresa, cliente):
    factura = _factura(cliente, "UI-5", 5, Factura.EstadoPago.NO_PAGADA, 3, "1250000.00")

    resp = api_admin.get(f"{ABONO}?factura_uuid={factura.uuid}")

    assert resp.status_code == 200
    html = resp.content.decode()
    assert 'id="btn-cobrar-todo"' in html
    # El valor va con punto: un <input type=number> rechaza la coma decimal localizada.
    assert 'data-saldo="1250000.00"' in html
    assert 'max="1250000.00"' in html
