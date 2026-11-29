"""
Revision en navegador de las pantallas de Contabilidad (2026-11-28): lo que fallaba y se puede
comprobar en el HTML que entrega el servidor.
"""

import datetime as dt
from decimal import Decimal

import pytest
from django.core.management import call_command
from django.test import Client
from django.utils import timezone

from apps.contabilidad.models import (
    AsientoContable,
    CuentaContable,
    MovimientoContable,
    PeriodoContable,
)

API = "/api/v1/contabilidad/"
ASIENTOS = API + "asientos-contables/"
CUENTAS = API + "cuentas-contables/"
PERIODOS = API + "periodos-contables/"
D = Decimal


@pytest.fixture
def semillas(empresa):
    for comando in ("seed_cuentas_puc_pymes", "seed_tipos_comprobante"):
        call_command(comando, verbosity=0)
    call_command("seed_periodos_contables", year="2026", verbosity=0)


@pytest.fixture
def admin(usuario_admin):
    cliente = Client()
    cliente.force_login(usuario_admin)
    return cliente


def _html(cliente, url):
    respuesta = cliente.get(url)
    assert respuesta.status_code == 200, respuesta.content
    return respuesta.content.decode()


def _borrador(debe="100.00", haber="90.00"):
    asiento = AsientoContable.objects.create(
        numero="UI-1",
        fecha=dt.date(2026, 1, 15),
        descripcion="pantallas",
        estado="BORRADOR",
        debe_total=D(debe),
        haber_total=D(haber),
        total_debe=D(debe),
        total_haber=D(haber),
    )
    for orden, (codigo, d, h) in enumerate((("111005", debe, "0"), ("130505", "0", haber)), 1):
        MovimientoContable.objects.create(
            asiento=asiento,
            cuenta=CuentaContable.objects.get(codigo=codigo),
            cuenta_codigo=codigo,
            debe=D(d),
            haber=D(h),
            orden=orden,
        )
    return asiento


class TestAsientos:
    def test_el_detalle_resta_para_mostrar_la_diferencia(self, semillas, admin):
        html = _html(admin, f"{ASIENTOS}{_borrador().uuid}/render-offcanvas/detalle/")

        assert "$10,00" in html or "$10.00" in html

    def test_el_detalle_no_se_abre_a_si_mismo(self, semillas, admin):
        """La lista ya lo abre: un segundo `show` desde la plantilla destruia el panel a medio abrir."""
        html = _html(admin, f"{ASIENTOS}{_borrador().uuid}/render-offcanvas/detalle/")

        assert "<script" not in html

    def test_editar_trae_la_fecha(self, semillas, admin):
        html = _html(admin, f"{ASIENTOS}{_borrador().uuid}/render-offcanvas/editar/")

        assert 'value="2026-01-15"' in html


class TestOrigenDelAsiento:
    def _detalle(self, admin, asiento, **origen):
        AsientoContable.objects.filter(pk=asiento.pk).update(**origen)
        return _html(admin, f"{ASIENTOS}{asiento.uuid}/render-offcanvas/detalle/")

    def test_dice_de_que_documento_viene(self, semillas, admin):
        cuenta = CuentaContable.objects.get(codigo="111005")
        html = self._detalle(
            admin,
            _borrador(),
            documento_origen_app="contabilidad",
            documento_origen_modelo="CuentaContable",
            documento_origen_id=cuenta.pk,
        )

        assert "Documento de origen" in html
        assert f"{CuentaContable._meta.verbose_name}: {cuenta}" in html

    def test_avisa_si_el_documento_ya_no_existe(self, semillas, admin):
        html = self._detalle(
            admin,
            _borrador(),
            documento_origen_app="facturas",
            documento_origen_modelo="Factura",
            documento_origen_id=987654,
        )

        assert "987654: ya no existe" in html

    def test_un_origen_que_no_es_un_documento_guardado_no_falla(self, semillas, admin):
        html = self._detalle(
            admin,
            _borrador(),
            documento_origen_app="contabilidad",
            documento_origen_modelo="CierreAnual",
            documento_origen_id=2026,
        )

        assert "CierreAnual 2026" in html

    def test_un_asiento_manual_no_muestra_origen(self, semillas, admin):
        html = _html(admin, f"{ASIENTOS}{_borrador().uuid}/render-offcanvas/detalle/")

        assert "Documento de origen" not in html


class TestCuentas:
    def test_editar_y_ver_conservan_la_cuenta_padre(self, semillas, admin):
        padre = CuentaContable.objects.get(codigo="1105")
        cuenta = CuentaContable.objects.get(codigo="111005")
        cuenta.cuenta_padre = padre
        cuenta.save(update_fields=["cuenta_padre"])

        editar = _html(admin, f"{CUENTAS}{cuenta.uuid}/render-offcanvas/editar/")
        detalle = _html(admin, f"{CUENTAS}{cuenta.uuid}/render-offcanvas/detalle/")

        assert f"const currentPadreId = '{padre.id}';" in editar
        assert f"{padre.codigo} · {padre.nombre}" in detalle


class TestPeriodos:
    def test_editar_trae_las_fechas(self, semillas, admin):
        periodo = PeriodoContable.objects.get(periodo="2026-01")

        html = _html(admin, f"{PERIODOS}{periodo.uuid}/render-offcanvas/editar/")

        assert 'value="2026-01-01"' in html
        assert 'value="2026-01-31"' in html

    def test_la_fecha_de_cierre_solo_aparece_si_esta_cerrado(self, semillas, admin):
        periodo = PeriodoContable.objects.get(periodo="2026-01")
        periodo.fecha_cierre = timezone.now()
        periodo.save(update_fields=["fecha_cierre"])
        url = f"{PERIODOS}{periodo.uuid}/render-offcanvas/detalle/"

        abierto = _html(admin, url)
        PeriodoContable.objects.filter(pk=periodo.pk).update(estado="CERRADO")
        cerrado = _html(admin, url)

        assert "Fecha de Cierre" not in abierto
        assert "Fecha de Cierre" in cerrado

    def test_no_se_ofrece_el_cierre_anual_con_meses_abiertos(self, semillas, admin):
        html = _html(admin, f"{PERIODOS}render-offcanvas/cierre-anual/?anio=2026")

        assert "ctb-anual-confirmar" not in html
