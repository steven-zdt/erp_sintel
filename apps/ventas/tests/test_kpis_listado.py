"""Indicadores del listado de Ventas: monto y cantidad por estado, y comparativo mensual."""

import datetime as dt
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.clientes.models import Cliente
from apps.ventas.models import Venta

pytestmark = pytest.mark.django_db


def _venta(cliente, estado, total, fecha):
    return Venta.objects.create(
        cliente=cliente,
        fecha_emision=fecha,
        estado=estado,
        subtotal=total,
        total_neto=total,
    )


def _kpis(client, usuario):
    # La vista es HTMX con sesion (LoginRequiredMixin), no API con token.
    client.force_login(usuario)
    return client.get(reverse("ventas:tabla"))


@pytest.fixture
def cliente():
    return Cliente.objects.create(
        tipo_persona="JURIDICA",
        tipo_documento="NIT",
        numero_documento="900123456",
        razon_social="Cliente KPI SAS",
        regimen_tributario="ORDINARIO",
    )


def test_kpis_agrupan_por_estado_y_comparan_con_el_mes_anterior(client, usuario_admin, cliente):
    hoy = timezone.localdate()
    mes_pasado = hoy.replace(day=1) - dt.timedelta(days=1)
    _venta(cliente, Venta.Estado.FACTURADA_DIAN, Decimal("200000"), hoy)
    _venta(cliente, Venta.Estado.BORRADOR, Decimal("50000"), hoy)
    _venta(cliente, Venta.Estado.ANULADA, Decimal("999999"), hoy)
    _venta(cliente, Venta.Estado.FACTURADA_DIAN, Decimal("100000"), mes_pasado)

    resp = _kpis(client, usuario_admin)

    assert resp.status_code == 200
    ctx = resp.context
    assert ctx["facturadas"] == {"n": 2, "monto": Decimal("300000.00")}
    assert ctx["borradores"]["n"] == 1
    assert ctx["anuladas"]["monto"] == Decimal("999999.00")
    assert ctx["total_ventas"] == 4
    # El mes no cuenta anuladas: 200000 + 50000 frente a 100000 del mes pasado.
    assert ctx["mes_monto"] == Decimal("250000.00")
    assert ctx["mes_variacion"] == 150


def test_kpis_sin_ventas_en_el_mes_anterior_no_inventan_variacion(client, usuario_admin, cliente):
    _venta(cliente, Venta.Estado.FACTURADA_DIAN, Decimal("1000"), timezone.localdate())

    ctx = _kpis(client, usuario_admin).context

    assert ctx["mes_variacion"] is None


def test_kpis_sin_datos_devuelven_ceros(client, usuario_admin):
    ctx = _kpis(client, usuario_admin).context

    assert ctx["total_ventas"] == 0
    assert ctx["facturadas"] == {"n": 0, "monto": Decimal("0")}
    assert ctx["mes_monto"] == Decimal("0")
