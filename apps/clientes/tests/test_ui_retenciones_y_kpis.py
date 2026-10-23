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


def test_kpis_suman_la_cartera_pendiente_y_lo_vencido(client, usuario_admin, retenedor):
    for numero, total, pagado, dias in (
        ("FV-1", "1000000", "0", -10),  # vencida
        ("FV-2", "500000", "200000", 15),  # parcial, vigente
        ("FV-3", "900000", "900000", -40),  # pagada: no cuenta
    ):
        Cartera.objects.create(
            cliente=retenedor,
            numero_factura=numero,
            fecha_emision=HOY - dt.timedelta(days=60),
            fecha_vencimiento=HOY + dt.timedelta(days=dias),
            valor_total=Decimal(total),
            valor_pagado=Decimal(pagado),
        )
    client.force_login(usuario_admin)

    ctx = client.get(reverse("clientes:cliente-tabla")).context

    assert ctx["por_cobrar"] == {
        "monto": Decimal("1300000.00"),
        "clientes": 1,
        "vencido": Decimal("1000000.00"),
    }


def test_kpis_sin_cartera_no_inventan_deuda(client, usuario_admin):
    client.force_login(usuario_admin)

    ctx = client.get(reverse("clientes:cliente-tabla")).context

    assert ctx["por_cobrar"] == {"monto": Decimal("0"), "clientes": 0, "vencido": Decimal("0")}
