"""Balance de prueba: trae todas las cuentas con saldo o movimiento y por eso cuadra."""

import itertools
from datetime import date
from decimal import Decimal as D

import pytest

from apps.contabilidad.models import AsientoContable, MovimientoContable
from apps.contabilidad.services.selectors import balance_prueba_selector

pytestmark = pytest.mark.django_db
_contador = itertools.count(1)


def _asiento(fecha, lineas, estado="APROBADO"):
    asiento = AsientoContable.objects.create(
        numero=f"BP-{next(_contador)}", fecha=fecha, descripcion="balance de prueba", estado=estado
    )
    for cuenta, debe, haber in lineas:
        MovimientoContable.objects.create(
            asiento=asiento, cuenta_codigo=cuenta, debe=D(debe), haber=D(haber)
        )


def _firmado(fila, campo):
    return fila[campo] if fila["codigo"][0] in "1567" else -fila[campo]


def test_incluye_las_cuentas_con_saldo_anterior_y_sin_movimiento():
    _asiento(date(2025, 12, 31), [("143505", 100, 0), ("310505", 0, 100)])
    _asiento(date(2025, 12, 31), [("110505", 40, 0), ("220505", 0, 40)])
    _asiento(date(2025, 12, 31), [("220505", 40, 0), ("110505", 0, 40)])  # saldadas antes
    _asiento(date(2026, 3, 1), [("111005", 25, 0), ("413501", 0, 25)])
    _asiento(date(2026, 3, 2), [("720505", 5, 0), ("111005", 0, 5)])  # costo de produccion
    _asiento(date(2026, 3, 3), [("111005", 999, 0), ("413501", 0, 999)], estado="BORRADOR")

    filas = {f["codigo"]: f for f in balance_prueba_selector("2026-01-01", "2026-12-31")}

    assert sorted(filas) == ["111005", "143505", "310505", "413501", "720505"]
    inventario = filas["143505"]
    assert (inventario["saldo_anterior"], inventario["debito"], inventario["nuevo_saldo"]) == (
        D("100"),
        D("0"),
        D("100"),
    )
    assert filas["720505"]["nuevo_saldo"] == D("5")  # la clase 7 es debito
    assert sum(f["debito"] - f["credito"] for f in filas.values()) == 0
    for campo in ("saldo_anterior", "nuevo_saldo"):
        assert sum(_firmado(f, campo) for f in filas.values()) == 0, campo
