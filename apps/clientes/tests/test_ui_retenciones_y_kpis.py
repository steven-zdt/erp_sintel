"""UI de Clientes: el formulario trae las retenciones del cliente y los indicadores suman la cartera.

Regresion: el formulario de edicion no traia los campos de retencion pero el JS los enviaba siempre
apagados, asi que guardar sin tocar nada dejaba al cliente sin retenciones.
"""

import datetime as dt
from decimal import Decimal

import pytest
from django.urls import reverse

from apps.clientes.models import Cartera, Cliente

pytestmark = pytest.mark.django_db

HOY = dt.date.today()


@pytest.fixture
def retenedor():
    return Cliente.objects.create(
        tipo_persona="NATURAL",
        tipo_documento="CC",
        numero_documento="810000001",
        razon_social="Cliente Retenedor UI",
        regimen_tributario="ORDINARIO",
        es_retenedor=True,
        aplica_retefuente=True,
        retefuente_porcentaje=Decimal("3.5"),
    )


def _html(resp):
    return resp.content.decode()


def test_editar_precarga_las_retenciones_del_cliente(api_admin, retenedor):
    resp = api_admin.get(f"/api/v1/clientes/{retenedor.uuid}/render-offcanvas/editar/")

    assert resp.status_code == 200
    html = _html(resp)
    assert 'id="cliente-es_retenedor"' in html
    # El valor va con punto (un <input type=number> rechaza la coma decimal localizada).
    assert 'value="3.50"' in html
    assert 'id="cliente-aplica_retefuente"' in html
    assert "checked" in html.split('id="cliente-es_retenedor"')[1].split(">")[0]
    # El panel de retenciones no queda oculto para quien ya es retenedor.
    assert 'class="col-12 " id="contenedor-retenciones"' in html


def test_crear_ofrece_los_campos_de_retencion(api_admin):
    resp = api_admin.get("/api/v1/clientes/render-offcanvas/crear/")

    assert resp.status_code == 200
    html = _html(resp)
    for campo in ("es_retenedor", "aplica_retefuente", "aplica_reteica", "aplica_reteiva"):
        assert f'id="cliente-{campo}"' in html


def _factura_venta(retenedor, numero, total, *, tipo="FE", vence_en=10):
    from django.utils import timezone

    from apps.facturas.models import Factura

    return Factura.objects.create(
        numero=numero,
        consecutivo=int("".join(c for c in numero if c.isdigit()) or 1),
        naturaleza=Factura.Naturaleza.VENTA,
        tipo=tipo,
        estado_pago=Factura.EstadoPago.NO_PAGADA,
        emisor_nit="900000001",
        emisor_razon_social="Emisor",
        receptor_nit=retenedor.numero_documento,
        receptor_razon_social=retenedor.razon_social,
        cliente_uuid=retenedor.uuid,
        fecha_emision=timezone.now(),
        payment_due_date=HOY + dt.timedelta(days=vence_en),
        subtotal=Decimal(total),
        total=Decimal(total),
    )


def _cartera_de(factura, retenedor, pagado="0"):
    return Cartera.objects.create(
        cliente=retenedor,
        numero_factura=factura.numero,
        factura_uuid=factura.uuid,
        fecha_emision=HOY - dt.timedelta(days=60),
        fecha_vencimiento=factura.payment_due_date,
        valor_total=factura.total,
        valor_pagado=Decimal(pagado),
    )


def test_kpis_suman_la_cartera_pendiente_y_lo_vencido(client, usuario_admin, retenedor):
    _factura_venta(retenedor, "FV1", "1000000", vence_en=-10)  # vencida, sin pago
    f2 = _factura_venta(retenedor, "FV2", "500000", vence_en=15)  # parcial, vigente
    _cartera_de(f2, retenedor, pagado="200000")
    client.force_login(usuario_admin)

    ctx = client.get(reverse("clientes:cliente-tabla")).context

    assert ctx["por_cobrar"] == {
        "monto": Decimal("1300000.00"),
        "clientes": 1,
        "vencido": Decimal("1000000.00"),
    }


def test_por_cobrar_coincide_con_cartera_y_la_nota_credito_no_es_deuda(retenedor):
    """G2-01: una NC con fila fisica de Cartera no suma deuda; Clientes == KPIs de Cartera."""
    from apps.clientes.services.selectors import CarteraSelector, ClienteSelector

    _factura_venta(retenedor, "FV10", "800000")
    nc = _factura_venta(retenedor, "NC11", "2616418.49", tipo="NC")
    _cartera_de(nc, retenedor)  # la fila que no debe contar

    por_cobrar = ClienteSelector.get_por_cobrar()
    kpis = CarteraSelector.get_cartera_kpis_facturas_venta()

    assert por_cobrar["monto"] == Decimal(kpis["pendiente_monto"]) == Decimal("800000.00")
    assert por_cobrar["clientes"] == 1
    assert por_cobrar["vencido"] == Decimal(kpis["vencido_monto"])


def test_kpis_sin_cartera_no_inventan_deuda(client, usuario_admin):
    client.force_login(usuario_admin)

    ctx = client.get(reverse("clientes:cliente-tabla")).context

    assert ctx["por_cobrar"] == {"monto": Decimal("0"), "clientes": 0, "vencido": Decimal("0")}
