"""Fase 5 del plan de parseo: el contabilizador no cruza ejercicios y rechaza documento sin fecha o sin periodo."""

import datetime as dt
from decimal import Decimal

import pytest

from apps.contabilidad.integracion.contabilizador import Contabilizador
from apps.contabilidad.models import (
    AsientoContable,
    CuentaContable,
    MovimientoContable,
    PeriodoContable,
)
from apps.contabilidad.services.selectors import balance_prueba_selector


def _periodo(anio, mes, ultimo):
    return PeriodoContable.objects.create(
        periodo=f"{anio}-{mes:02d}",
        fecha_inicio=dt.date(anio, mes, 1),
        fecha_fin=dt.date(anio, mes, ultimo),
        estado="ABIERTO",
    )


@pytest.mark.django_db
def test_sin_fecha_no_se_resuelve_periodo():
    with pytest.raises(ValueError, match="sin fecha valida"):
        Contabilizador()._resolver_periodo(None)


@pytest.mark.django_db
def test_sin_periodo_no_se_sustituye_por_otro():
    _periodo(2095, 1, 31)  # existe un periodo abierto, pero no el de la fecha
    with pytest.raises(ValueError, match="No existe periodo contable"):
        Contabilizador()._resolver_periodo(dt.date(2094, 12, 31))


@pytest.mark.django_db
def test_fin_de_anio_cae_en_su_propio_ejercicio():
    p94 = _periodo(2094, 12, 31)
    p95 = _periodo(2095, 1, 31)
    c = Contabilizador()
    assert c._resolver_periodo(dt.date(2094, 12, 31)) == p94
    assert c._resolver_periodo(dt.date(2095, 1, 1)) == p95


@pytest.mark.django_db
def test_balance_de_prueba_no_mezcla_ejercicios():
    caja = CuentaContable.objects.create(codigo="110599", nombre="Caja", tipo="ACTIVO")
    ing = CuentaContable.objects.create(codigo="413599", nombre="Ventas", tipo="INGRESO")
    for numero, fecha, monto in (("AI-1", "2094-12-31", "100.00"), ("AI-2", "2095-01-01", "40.00")):
        a = AsientoContable.objects.create(
            numero=numero, fecha=fecha, descripcion="x", estado="BORRADOR"
        )
        MovimientoContable.objects.create(
            asiento=a, cuenta=caja, debe=Decimal(monto), haber=Decimal("0"), orden=1
        )
        MovimientoContable.objects.create(
            asiento=a, cuenta=ing, debe=Decimal("0"), haber=Decimal(monto), orden=2
        )
        AsientoContable.objects.filter(pk=a.pk).update(estado="APROBADO")
    y94 = {f["codigo"]: f for f in balance_prueba_selector("2094-01-01", "2094-12-31")}
    y95 = {f["codigo"]: f for f in balance_prueba_selector("2095-01-01", "2095-12-31")}
    assert y94["110599"]["debito"] == Decimal("100.00")
    assert y95["110599"]["debito"] == Decimal("40.00")


@pytest.mark.django_db
def test_pantalla_y_exportacion_de_estados_financieros_usan_la_misma_fuente(api_admin, monkeypatch):
    """Invariante 7: la pantalla y el archivo se arman con el mismo `construir(corte)` (un solo ejercicio)."""
    from apps.contabilidad.services import estados_financieros_export as ef

    llamadas = []
    real = ef.construir

    def espia(corte, **kw):
        llamadas.append((corte, kw.get("comparativo")))
        return real(corte, **kw)

    monkeypatch.setattr(ef, "construir", espia)
    q = "corte=2094-12-31&sin_comparativo=true"
    base = "/api/v1/contabilidad/asientos-contables/"
    pantalla = api_admin.get(f"{base}reporte-estados-financieros/?{q}")
    archivo = api_admin.get(f"{base}reporte-estados-financieros-export/?{q}&formato=xlsx")
    assert pantalla.status_code == 200 and archivo.status_code == 200
    assert len(llamadas) == 2 and llamadas[0] == llamadas[1] == (dt.date(2094, 12, 31), False)
