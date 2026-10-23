"""Tarjetas de Ordenes de Compra: una por paso del ciclo y comparativo del mes."""

import datetime as dt
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.compras.models import OrdenCompra, PlantillaOrdenCompra
from apps.empresa.models import Sede
from apps.proveedores.models import Proveedor

pytestmark = pytest.mark.django_db


@pytest.fixture
def base():
    sede = Sede.objects.create(nombre="Sede KPI")
    plantilla = PlantillaOrdenCompra.objects.create(
        nombre="Plantilla KPI",
        tipo_documento="ORDEN_COMPRA",
        prefijo="K",
        rango_desde=1,
        rango_hasta=999,
        consecutivo_actual=1,
        vigente=True,
    )
    proveedor = Proveedor.objects.create(
        tipo_persona="JURIDICA",
        tipo_documento="NIT",
        numero_documento="830000001",
        razon_social="Proveedor KPI",
        regimen_tributario="ORDINARIO",
    )
    return sede, plantilla, proveedor


def _orden(base, consecutivo, estado, total, fecha):
    sede, plantilla, proveedor = base
    return OrdenCompra.objects.create(
        sede=sede,
        plantilla=plantilla,
        consecutivo=consecutivo,
        numero_documento=f"K-{consecutivo}",
        proveedor=proveedor,
        fecha=fecha,
        estado=estado,
        subtotal=Decimal(total),
        total=Decimal(total),
    )


def _kpis(client, usuario):
    # La vista es HTMX con sesion (LoginRequiredMixin), no API con token.
    client.force_login(usuario)
    return client.get(reverse("compras:tabla"))


def test_kpis_agrupan_por_paso_del_ciclo(client, usuario_admin, base):
    hoy = timezone.localdate()
    _orden(base, 1, "BORRADOR", "100000", hoy)
    _orden(base, 2, "PENDIENTE", "200000", hoy)
    _orden(base, 3, "APROBADA", "300000", hoy)
    _orden(base, 4, "PARCIAL", "400000", hoy)
    _orden(base, 5, "RECIBIDA", "500000", hoy)
    _orden(base, 6, "ANULADA", "999999", hoy)

    ctx = _kpis(client, usuario_admin).context

    assert ctx["borrador"] == {"n": 1, "monto": Decimal("100000.00")}
    assert ctx["pendiente"] == {"n": 1, "monto": Decimal("200000.00")}
    assert ctx["aprobada"] == {"n": 1, "monto": Decimal("300000.00")}
    assert ctx["parcial"]["n"] == 1
    assert ctx["recibida"] == {"n": 1, "monto": Decimal("500000.00")}
    assert ctx["total_ordenes"] == 6


def test_el_mes_cuenta_solo_ordenes_comprometidas_y_se_compara_con_el_anterior(
    client, usuario_admin, base
):
    hoy = timezone.localdate()
    mes_pasado = hoy.replace(day=1) - dt.timedelta(days=1)
    _orden(base, 1, "APROBADA", "200000", hoy)
    _orden(base, 2, "BORRADOR", "999999", hoy)  # aun no compromete dinero
    _orden(base, 3, "ANULADA", "888888", hoy)  # nunca
    _orden(base, 4, "RECIBIDA", "100000", mes_pasado)

    ctx = _kpis(client, usuario_admin).context

    assert ctx["mes_monto"] == Decimal("200000.00")
    assert ctx["mes_variacion"] == 100  # 200.000 frente a 100.000


def test_sin_compras_el_mes_anterior_no_hay_variacion(client, usuario_admin, base):
    _orden(base, 1, "APROBADA", "50000", timezone.localdate())

    ctx = _kpis(client, usuario_admin).context

    assert ctx["mes_variacion"] is None


def test_sin_ordenes_todo_en_cero(client, usuario_admin):
    ctx = _kpis(client, usuario_admin).context

    assert ctx["total_ordenes"] == 0
    assert ctx["mes_monto"] == Decimal("0")
    assert ctx["pendiente"] == {"n": 0, "monto": Decimal("0")}
