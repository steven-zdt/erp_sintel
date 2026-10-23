"""Tarjetas de Gastos: gastado en el mes, lo que mas pesa, vigentes y anulados."""

import datetime as dt
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.empresa.models import Sede
from apps.gastos.models import DocumentoSoporte, ResolucionDIAN
from apps.proveedores.models import Proveedor

pytestmark = pytest.mark.django_db

HOY = dt.date.today()


@pytest.fixture
def base():
    sede = Sede.objects.create(nombre="Sede Gastos KPI")
    resolucion = ResolucionDIAN.objects.create(
        numero_resolucion="KPI-1",
        fecha_resolucion=HOY - dt.timedelta(days=100),
        fecha_inicio=HOY - dt.timedelta(days=100),
        fecha_fin=HOY + dt.timedelta(days=200),
        rango_desde=1,
        rango_hasta=500,
        prefijo="DS",
        vigente=True,
    )
    proveedor = Proveedor.objects.create(
        tipo_persona="JURIDICA",
        tipo_documento="NIT",
        numero_documento="840000001",
        razon_social="Proveedor Gasto KPI",
        regimen_tributario="ORDINARIO",
    )
    return sede, resolucion, proveedor


def _gasto(base, consecutivo, categoria, total, fecha, anulado=False):
    sede, resolucion, proveedor = base
    return DocumentoSoporte.objects.create(
        resolucion_dian=resolucion,
        consecutivo=consecutivo,
        categoria_contable=categoria,
        fecha=fecha,
        proveedor=proveedor,
        numero_documento_proveedor=f"F-{consecutivo}",
        subtotal=Decimal(total),
        iva=Decimal("0"),
        total=Decimal(total),
        sede=sede,
        anulado=anulado,
    )


def _kpis(client, usuario):
    # La vista es HTMX con sesion (LoginRequiredMixin), no API con token.
    client.force_login(usuario)
    return client.get(reverse("gastos:documentos-tabla"))


def test_el_mes_no_cuenta_anulados_y_se_compara_con_el_anterior(client, usuario_admin, base):
    hoy = timezone.localdate()
    mes_pasado = hoy.replace(day=1) - dt.timedelta(days=1)
    _gasto(base, 1, "ARRENDAMIENTOS", "300000", hoy)
    _gasto(base, 2, "HONORARIOS", "100000", hoy)
    _gasto(base, 3, "HONORARIOS", "999999", hoy, anulado=True)  # no suma
    _gasto(base, 4, "ARRENDAMIENTOS", "200000", mes_pasado)

    ctx = _kpis(client, usuario_admin).context

    assert ctx["mes_monto"] == Decimal("400000.00")
    assert ctx["mes_variacion"] == 100  # 400.000 frente a 200.000
    assert ctx["vigentes"] == {"n": 3, "monto": Decimal("600000.00")}
    assert ctx["anulados"] == 1
    assert ctx["total_documentos"] == 4


def test_la_categoria_principal_es_la_que_mas_pesa_con_su_porcentaje(client, usuario_admin, base):
    hoy = timezone.localdate()
    _gasto(base, 1, "ARRENDAMIENTOS", "300000", hoy)
    _gasto(base, 2, "HONORARIOS", "100000", hoy)

    principal = _kpis(client, usuario_admin).context["categoria_principal"]

    assert principal["nombre"] == "Arrendamientos"  # la etiqueta, no el codigo
    assert principal["monto"] == Decimal("300000.00")
    assert principal["porcentaje"] == 75


def test_sin_gastos_no_hay_categoria_principal_ni_variacion(client, usuario_admin):
    ctx = _kpis(client, usuario_admin).context

    assert "categoria_principal" not in ctx
    assert ctx["mes_variacion"] is None
    assert ctx["vigentes"] == {"n": 0, "monto": Decimal("0")}
    assert ctx["total_documentos"] == 0


def test_el_detalle_muestra_la_categoria_con_su_etiqueta(client, usuario_admin, base):
    """Regresion: el detalle pedia un atributo del serializador a la instancia del modelo y salia vacio."""
    gasto = _gasto(base, 1, "HONORARIOS", "100000", timezone.localdate())
    client.force_login(usuario_admin)

    resp = client.get(f"/api/v1/gastos/render-offcanvas/detalle/?uuid={gasto.uuid}")

    assert resp.status_code == 200
    assert "Honorarios" in resp.content.decode()
