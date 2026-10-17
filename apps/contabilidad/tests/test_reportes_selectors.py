"""
Balance de Prueba y Estado de Resultados agregan movimientos de asientos
APROBADOS en el rango (regresion: el barrido de empresa_id dejo un lookup
`asiento__asiento__fecha` -> FieldError/500 en ambos reportes).
"""

from decimal import Decimal

import pytest

from apps.contabilidad.models import AsientoContable, CuentaContable, MovimientoContable
from apps.contabilidad.services.selectors import (
    balance_prueba_selector,
    estado_resultados_selector,
)


@pytest.fixture
def asiento_aprobado(db):
    caja = CuentaContable.objects.create(codigo="110505", nombre="Caja", tipo="ACTIVO")
    ingreso = CuentaContable.objects.create(codigo="413505", nombre="Ventas", tipo="INGRESO")
    asiento = AsientoContable.objects.create(
        numero="RS-001", fecha="2026-06-15", descripcion="Venta contado", estado="BORRADOR"
    )
    MovimientoContable.objects.create(
        asiento=asiento, cuenta=caja, debe=Decimal("500.00"), haber=Decimal("0.00"), orden=1
    )
    MovimientoContable.objects.create(
        asiento=asiento, cuenta=ingreso, debe=Decimal("0.00"), haber=Decimal("500.00"), orden=2
    )
    AsientoContable.objects.filter(pk=asiento.pk).update(estado="APROBADO")
    return asiento


def test_balance_prueba_incluye_movimientos_del_rango(asiento_aprobado):
    filas = {f["codigo"]: f for f in balance_prueba_selector("2026-06-01", "2026-06-30")}
    assert filas["110505"]["debito"] == Decimal("500.00")
    assert filas["413505"]["credito"] == Decimal("500.00")


def test_balance_prueba_excluye_fuera_de_rango(asiento_aprobado):
    filas = {f["codigo"]: f for f in balance_prueba_selector("2026-07-01", "2026-07-31")}
    assert filas.get("110505", {}).get("debito", Decimal("0")) == Decimal("0")


def test_estado_resultados_incluye_ingresos(asiento_aprobado):
    resultado = estado_resultados_selector("2026-06-01", "2026-06-30")
    assert "413505" in str(resultado)
