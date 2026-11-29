"""Avisos de calidad del informe (plan post-auditoria, Fase 2): saldos contrarios y movimientos sin tercero."""

import itertools
from datetime import date
from decimal import Decimal as D

import pytest
from django.core.management import call_command

from apps.contabilidad.models import AsientoContable, CuentaContable, MovimientoContable
from apps.contabilidad.services import informe_service

pytestmark = pytest.mark.django_db
CORTE = date(2026, 3, 31)
TIPOS = ("saldo_contrario_naturaleza", "movimientos_sin_tercero")
_contador = itertools.count(1)


def _asiento(fecha, lineas, estado="APROBADO"):
    asiento = AsientoContable.objects.create(
        numero=f"CAL-{next(_contador)}", fecha=fecha, descripcion="calidad", estado=estado
    )
    for cuenta, debe, haber, nit in lineas:
        MovimientoContable.objects.create(
            asiento=asiento, cuenta_codigo=cuenta, debe=D(debe), haber=D(haber), tercero_nit=nit
        )


def _avisos():
    return {
        e["tipo"]: e for e in informe_service.naturaleza(CORTE)["excepciones"] if e["tipo"] in TIPOS
    }


@pytest.fixture(autouse=True)
def periodos(empresa):
    call_command("seed_periodos_contables", year="2026", verbosity=0)


def test_un_libro_ordenado_no_genera_avisos():
    _asiento(date(2026, 2, 1), [("130505", 50, 0, "900"), ("413501", 0, 50, "900")])
    # Contrapartidas de activo y posicion neta de IVA: su saldo "al reves" es el normal.
    _asiento(date(2026, 2, 2), [("519505", 9, 0, ""), ("159215", 0, 9, "")])
    _asiento(date(2026, 2, 3), [("240802", 4, 0, ""), ("111005", 0, 4, "")])
    _asiento(date(2026, 2, 4), [("220505", 70, 0, ""), ("111005", 0, 70, "")], estado="BORRADOR")
    _asiento(date(2026, 4, 1), [("220505", 70, 0, ""), ("111005", 0, 70, "")])  # despues del corte
    assert _avisos() == {}


def test_avisa_el_saldo_contrario_y_el_movimiento_sin_tercero():
    _asiento(date(2026, 2, 1), [("237005", 25, 0, ""), ("111005", 0, 25, "")])
    _asiento(date(2026, 2, 2), [("519505", 8, 0, ""), ("130505", 0, 8, "900")])

    avisos = _avisos()

    contrario = avisos["saldo_contrario_naturaleza"]
    assert contrario["severidad"] == informe_service.AVISO and contrario["cantidad"] == 2
    assert "237005 (debito 25.00)" in contrario["detalle"]
    assert "130505 (credito 8.00)" in contrario["detalle"]
    sin_tercero = avisos["movimientos_sin_tercero"]
    assert sin_tercero["severidad"] == informe_service.AVISO and sin_tercero["cantidad"] == 1
    assert "237005 (1)" in sin_tercero["detalle"]


def test_tambien_cuenta_las_cuentas_que_exigen_tercero():
    CuentaContable.objects.update_or_create(
        codigo="519505", defaults={"nombre": "Gasto con tercero", "nivel": 6, "exige_tercero": True}
    )
    _asiento(date(2026, 2, 1), [("519505", 3, 0, ""), ("111005", 0, 3, "")])
    assert _avisos()["movimientos_sin_tercero"]["detalle"].count("519505 (1)") == 1


def _conciliacion():
    avisos = informe_service.naturaleza(CORTE)["excepciones"]
    return [e for e in avisos if e["tipo"] == "diferencia_conciliacion"]


def test_avisa_la_diferencia_entre_el_libro_y_un_modulo():
    _asiento(date(2026, 2, 1), [("130505", 50, 0, "900"), ("413501", 0, 50, "900")])

    (aviso,) = _conciliacion()

    assert aviso["severidad"] == informe_service.AVISO and aviso["cantidad"] == 1
    assert "50.00" in aviso["detalle"] and "31/03/2026" in aviso["detalle"]


def test_sin_diferencias_no_hay_aviso_de_conciliacion():
    _asiento(date(2026, 2, 1), [("519505", 9, 0, ""), ("111005", 0, 9, "")])

    assert _conciliacion() == []
