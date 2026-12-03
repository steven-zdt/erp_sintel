"""Lote B5 (Contabilidad) de la eliminacion en cascada, 2026-12-01: cuentas, tipos, periodos y asientos."""

import pytest
from django.core.management import call_command

from apps.contabilidad.models import (
    AsientoContable,
    CuentaContable,
    MovimientoContable,
    PeriodoContable,
    TipoComprobante,
)
from apps.contabilidad.tests.test_auditoria_lote_c import (
    ENERO,
    FEBRERO,
    _asiento,
    _cerrar_sin_controles,
)
from apps.core.eliminacion import eliminar_en_cascada, vista_previa


@pytest.fixture
def semillas(empresa):
    for comando in ("seed_cuentas_puc_pymes", "seed_tipos_comprobante"):
        call_command(comando, verbosity=0)
    call_command("seed_periodos_contables", year="2026", verbosity=0)


@pytest.mark.django_db
class TestCuenta:
    def test_borra_los_asientos_completos_que_la_usan(self, semillas):
        uno = _asiento("B5-1", ENERO, "110505", "413501", 100)
        otro = _asiento("B5-2", FEBRERO, "110505", "413501", 50)
        cuenta = CuentaContable.objects.get(codigo="413501")

        previa = vista_previa(cuenta)
        assert any("asientos completos" in a for a in previa["avisos"])
        eliminar_en_cascada(cuenta)

        assert not CuentaContable.objects.filter(pk=cuenta.pk).exists()
        # Nunca queda un asiento descuadrado: se fueron completos, con las dos lineas.
        assert not AsientoContable.objects.filter(pk__in=[uno.pk, otro.pk]).exists()
        assert not MovimientoContable.objects.filter(asiento_id__in=[uno.pk, otro.pk]).exists()

    def test_borra_en_un_periodo_cerrado(self, semillas):
        asiento = _asiento("B5-3", ENERO, "110505", "413501", 100)
        _cerrar_sin_controles("2026-01")
        eliminar_en_cascada(CuentaContable.objects.get(codigo="413501"))
        assert not AsientoContable.objects.filter(pk=asiento.pk).exists()
        assert PeriodoContable.objects.get(periodo="2026-01").estado == "CERRADO"

    def test_las_subcuentas_se_van_con_su_cuenta(self, semillas):
        padre = CuentaContable.objects.get(codigo="413501")
        hija = CuentaContable.objects.create(
            codigo="41350199", nombre="Hija B5", nivel=7, cuenta_padre=padre, tipo=padre.tipo
        )
        previa = vista_previa(padre)
        assert any("subcuenta" in a for a in previa["avisos"])
        eliminar_en_cascada(padre)
        assert not CuentaContable.objects.filter(pk__in=[padre.pk, hija.pk]).exists()


@pytest.mark.django_db
class TestTipoYPeriodo:
    def test_tipo_de_comprobante_borra_sus_asientos(self, semillas):
        asiento = _asiento("B5-4", ENERO, "110505", "413501", 100)
        tipo = TipoComprobante.objects.create(codigo="B5T", nombre="Tipo B5", prefijo="B5-")
        AsientoContable.objects.filter(pk=asiento.pk).update(tipo_comprobante_ref=tipo)
        eliminar_en_cascada(tipo)
        assert not TipoComprobante.objects.filter(pk=tipo.pk).exists()
        assert not AsientoContable.objects.filter(pk=asiento.pk).exists()

    def test_periodo_cerrado_se_borra_con_sus_asientos(self, semillas):
        asiento = _asiento("B5-5", FEBRERO, "110505", "413501", 70)
        _cerrar_sin_controles("2026-02")
        periodo = PeriodoContable.objects.get(periodo="2026-02")
        previa = vista_previa(periodo)
        assert any("cerrado" in a for a in previa["avisos"])
        eliminar_en_cascada(periodo)
        assert not PeriodoContable.objects.filter(periodo="2026-02").exists()
        assert not AsientoContable.objects.filter(pk=asiento.pk).exists()
