"""Estado de cambios en el patrimonio y tratamiento de los ajustes de apertura en el flujo de efectivo."""

import itertools
from datetime import date
from decimal import Decimal as D

import pytest

from apps.contabilidad.models import AsientoContable, MovimientoContable
from apps.contabilidad.services import estados_financieros as ef

BASE = "/api/v1/contabilidad/asientos-contables/"
_contador = itertools.count(1)
pytestmark = pytest.mark.django_db


def _asiento(fecha, lineas, descripcion="prueba patrimonio"):
    asiento = AsientoContable.objects.create(
        numero=f"PAT-{next(_contador)}", fecha=fecha, descripcion=descripcion, estado="APROBADO"
    )
    for cuenta, debe, haber in lineas:
        MovimientoContable.objects.create(
            asiento=asiento, cuenta_codigo=cuenta, debe=D(debe), haber=D(haber)
        )
    return asiento


@pytest.fixture
def libro_2026():
    """Apertura 31-dic-2025 (efectivo 100 = capital 60 + utilidades acumuladas 40) y movimientos de 2026."""
    _asiento(
        date(2025, 12, 31),
        [("111005", 100, 0), ("310505", 0, 60), ("370505", 0, 40)],
        "Saldos iniciales",
    )
    # Pasivo de 2025 omitido de la apertura, descubierto despues: ajuste del saldo inicial, sin efectivo.
    _asiento(
        date(2026, 1, 1),
        [("370505", 10, 0), ("220505", 0, 10)],
        "Ajuste de apertura: compras de 2025 pagadas en 2026",
    )
    _asiento(date(2026, 2, 1), [("111005", 50, 0), ("413501", 0, 50)])  # venta
    _asiento(date(2026, 3, 1), [("510506", 20, 0), ("111005", 0, 20)])  # gasto
    _asiento(date(2026, 4, 1), [("111005", 30, 0), ("310505", 0, 30)])  # aporte de capital
    _asiento(date(2026, 5, 1), [("220505", 10, 0), ("111005", 0, 10)])  # pago del pasivo omitido


def _fila(r, clave):
    return next(f for f in r["filas"] if f["clave"] == clave)


def test_el_estado_de_cambios_separa_apertura_resultado_y_aportes(libro_2026):
    r = ef.cambios_patrimonio(date(2026, 1, 1), date(2026, 12, 31))
    assert [c["clave"] for c in r["columnas"]] == [
        "capital_emitido",
        "otros_aportes",
        "ganancias_acumuladas",
        "ganancias_ejercicio",
    ]
    assert _fila(r, "saldo_inicial")["total"] == D("100")
    # El ajuste de apertura baja las utilidades acumuladas pero no es un movimiento del periodo.
    ajuste = _fila(r, "ajustes_apertura")
    assert ajuste["valores"]["ganancias_acumuladas"] == D("-10") and ajuste["total"] == D("-10")
    assert _fila(r, "resultado_periodo")["valores"]["ganancias_ejercicio"] == D("30")
    assert _fila(r, "otros_movimientos")["valores"]["capital_emitido"] == D("30")
    final = _fila(r, "saldo_final")
    assert final["total"] == D("150")  # 100 - 10 ajuste + 30 resultado + 30 aporte
    assert (
        sum(
            _fila(r, k)["total"]
            for k in ("saldo_inicial", "ajustes_apertura", "resultado_periodo", "otros_movimientos")
        )
        == final["total"]
    )
    assert r["verificacion"]["cuadra"] is True


def test_el_flujo_no_trata_el_ajuste_de_apertura_como_distribucion_de_utilidades(libro_2026):
    r = ef.flujo_efectivo(date(2026, 1, 1), date(2026, 12, 31), comparativo=False)
    lineas = {f["clave"]: f for a in r["actividades"] for f in a["lineas"]}
    # El pasivo omitido ya estaba en el saldo inicial: su pago es una salida de operacion, no hay "distribucion".
    assert lineas["var_cuentas_por_pagar"]["valor"] == D("-10.00")
    assert lineas["distribucion_utilidades"]["valor"] == D("0.00")
    assert lineas["aportes_patrimonio"]["valor"] == D("30.00")
    assert r["resumen"]["flujo_neto"]["valor"] == D("50.00")  # 100 -> 150
    assert r["verificacion"]["cuadra"] is True


def test_la_api_del_estado_de_cambios_en_el_patrimonio(api_admin, api_visor, libro_2026):
    url = f"{BASE}reporte-cambios-patrimonio/?fecha_inicio=2026-01-01&fecha_fin=2026-12-31"
    ok = api_admin.get(url)
    assert ok.status_code == 200
    cuerpo = ok.json()
    assert cuerpo["verificacion"]["cuadra"] is True
    assert (
        cuerpo["filas"][-1]["clave"] == "saldo_final" and cuerpo["filas"][-1]["total"] == "150.00"
    )
    assert api_visor.get(url).status_code == 200
    assert api_admin.get(f"{BASE}reporte-cambios-patrimonio/").status_code in (400, 422)


def test_el_resultado_es_el_mismo_en_resultados_patrimonio_y_balance(libro_2026):
    inicio, fin = date(2026, 1, 1), date(2026, 12, 31)
    utilidad = ef.estado_resultados(inicio, fin)["utilidad_neta"]
    patrimonio = ef.cambios_patrimonio(inicio, fin)
    balance = ef.situacion_financiera(fin, comparativo=False)
    del_balance = next(
        f["valor"] for f in _recorrer(balance) if f.get("clave") == "ganancias_ejercicio"
    )

    assert utilidad == D("30")
    assert _fila(patrimonio, "resultado_periodo")["total"] == utilidad == del_balance


def _recorrer(nodo):
    """Todos los diccionarios del reporte, a cualquier nivel."""
    if isinstance(nodo, dict):
        yield nodo
        nodo = list(nodo.values())
    if isinstance(nodo, list):
        for hijo in nodo:
            yield from _recorrer(hijo)
