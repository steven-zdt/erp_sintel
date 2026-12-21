"""Presentacion de los estados (plan post-auditoria, H-001 a H-005, H-010 y H-015): conciliacion del saldo inicial,
patrimonio sin efectivo fuera del flujo, una fila por concepto en el patrimonio, notas por bloques y fuente del
comparativo."""

import itertools
from datetime import date
from decimal import Decimal as D

import pytest

from apps.contabilidad.models import AsientoContable, MovimientoContable
from apps.contabilidad.services import estados_financieros as ef
from apps.contabilidad.services import estados_financieros_export as exportar
from tests.datos_privados import EEFF_PRESENTADOS, si_falta

INICIO, FIN = date(2026, 1, 1), date(2026, 12, 31)
CONCILIACION = "Conciliación del saldo inicial del flujo"
_contador = itertools.count(1)
pytestmark = pytest.mark.django_db


def _asiento(fecha, lineas, descripcion="prueba presentacion"):
    asiento = AsientoContable.objects.create(
        numero=f"PRE-{next(_contador)}", fecha=fecha, descripcion=descripcion, estado="APROBADO"
    )
    for cuenta, debe, haber in lineas:
        MovimientoContable.objects.create(
            asiento=asiento, cuenta_codigo=cuenta, debe=D(debe), haber=D(haber)
        )
    return asiento


def _apertura():
    """Efectivo 100 = capital 60 + resultado 2025 30 + acumuladas 10."""
    _asiento(
        date(2025, 12, 31),
        [("111005", 100, 0), ("310505", 0, 60), ("360505", 0, 30), ("370505", 0, 10)],
        "Saldos iniciales",
    )


def _filas(reporte):
    return {f["clave"]: f for f in reporte["filas"]}


def _lineas(reporte):
    return {f["clave"]: f["valor"] for a in reporte["actividades"] for f in a["lineas"]}


def _tablas(corte=FIN):
    return {t["titulo"]: t for t in exportar.construir(corte)["tablas"]}


def test_el_flujo_concilia_el_balance_con_el_saldo_inicial_ajustado():
    _apertura()
    ajuste = _asiento(
        INICIO,
        [("370505", 10, 0), ("220505", 0, 10)],
        "Ajuste de apertura: compras de 2025 pagadas en 2026",
    )
    _asiento(date(2026, 5, 1), [("220505", 10, 0), ("111005", 0, 10)])
    r = ef.flujo_efectivo(INICIO, FIN, comparativo=False)
    (fila,) = r["conciliacion_apertura"]
    assert fila["clave"] == "cuentas_por_pagar"
    claves = ("saldo_balance", "ajustes", "saldo_inicial", "saldo_final", "variacion")
    assert [fila[c] for c in claves] == [D("0"), D("10"), D("10"), D("0"), D("-10")]
    assert fila["variacion"] == _lineas(r)["var_cuentas_por_pagar"]
    assert [(a["numero"], a["valor"]) for a in fila["asientos"]] == [(ajuste.numero, D("10"))]

    tablas = _tablas()
    anexo = tablas[CONCILIACION]
    assert anexo["anexo"] and ajuste.numero in anexo["filas"][1][1][0]
    # El anexo va justo despues del flujo, y el estado de cambios nombra el comprobante del ajuste.
    titulos = list(tablas)
    assert titulos[titulos.index(CONCILIACION) - 1] == "Estado de Flujos de Efectivo"
    patrimonio = tablas["Estado de Cambios en el Patrimonio"]
    assert any(ajuste.numero in str(celdas[0]) for _e, celdas in patrimonio["filas"])


def test_sin_ajustes_de_apertura_no_hay_anexo_de_conciliacion():
    _apertura()
    assert ef.flujo_efectivo(INICIO, FIN)["conciliacion_apertura"] == []
    assert CONCILIACION not in _tablas()


@pytest.mark.parametrize("contrapartida", ["329505", "370505"])
def test_la_ppe_contra_patrimonio_no_es_compra_ni_financiacion(contrapartida):
    """Con o sin reclasificacion a resultados acumulados, nada de esto movio efectivo."""
    _apertura()
    _asiento(date(2026, 3, 1), [("152405", 500, 0), (contrapartida, 0, 500)])
    if contrapartida != "370505":
        _asiento(date(2026, 3, 2), [(contrapartida, 500, 0), ("370505", 0, 500)], "Correccion")
    r = ef.flujo_efectivo(INICIO, FIN, comparativo=False)
    lineas = _lineas(r)
    for clave in ("adquisicion_ppe", "aportes_patrimonio", "distribucion_utilidades"):
        assert lineas[clave] == D("0.00"), clave
    assert [n["valor"] for n in r["no_monetarias"]] == [D("500.00")]
    assert r["verificacion"]["cuadra"] is True
    pie = _tablas()["Estado de Flujos de Efectivo"]["pie"]
    assert any("sin efectivo" in p and "500,00" in p for p in pie)

    filas = _filas(ef.cambios_patrimonio(INICIO, FIN))
    columna = "otros_aportes" if contrapartida != "370505" else "ganancias_acumuladas"
    assert filas["reconocimiento_sin_efectivo"]["valores"][columna] == D("500")
    assert ("reclasificaciones" in filas) == (contrapartida != "370505")
    assert filas["otros_movimientos"]["total"] == 0
    assert all(v == 0 for v in filas["otros_movimientos"]["valores"].values())


def test_un_aporte_en_efectivo_y_una_capitalizacion_se_separan():
    _apertura()
    _asiento(date(2026, 2, 1), [("111005", 25, 0), ("310505", 0, 25)])  # aporte en efectivo
    capitaliza = _asiento(date(2026, 3, 1), [("370505", 7, 0), ("310505", 0, 7)], "Capitalizacion")
    r = ef.flujo_efectivo(INICIO, FIN, comparativo=False)
    lineas = _lineas(r)
    assert lineas["aportes_patrimonio"] == D("25.00")
    assert lineas["distribucion_utilidades"] == D("0.00")
    assert r["verificacion"]["cuadra"] is True
    filas = _filas(ef.cambios_patrimonio(INICIO, FIN))
    assert filas["reclasificaciones"]["valores"]["capital_emitido"] == D("7")
    assert [d["numero"] for d in filas["reclasificaciones"]["detalle"]] == [capitaliza.numero]
    assert filas["otros_movimientos"]["valores"]["capital_emitido"] == D("25")
    assert filas["otros_movimientos"]["total"] == D("25")


@pytest.mark.parametrize("con_asiento", [True, False])
def test_el_traslado_del_resultado_anterior_tiene_su_fila(con_asiento):
    _apertura()
    if con_asiento:
        _asiento(date(2026, 3, 1), [("360505", 30, 0), ("370505", 0, 30)], "Traslado")
    r = ef.cambios_patrimonio(INICIO, FIN)
    filas = _filas(r)
    traslado = filas["traslado_resultado"]
    assert traslado["total"] == 0
    assert traslado["valores"]["ganancias_ejercicio"] == D("-30")
    assert traslado["valores"]["ganancias_acumuladas"] == D("30")
    assert "reclasificaciones" not in filas
    assert all(v == 0 for v in filas["otros_movimientos"]["valores"].values())
    for columna in (c["clave"] for c in r["columnas"]):
        partes = sum(f["valores"][columna] for k, f in filas.items() if k != "saldo_final")
        assert partes == filas["saldo_final"]["valores"][columna], columna


def test_las_notas_de_impuestos_y_de_gastos_van_por_bloques():
    _apertura()
    _asiento(date(2026, 2, 1), [("135515", 40, 0), ("111005", 0, 40)])
    _asiento(date(2026, 2, 2), [("111005", 90, 0), ("240405", 0, 90)])
    _asiento(date(2026, 3, 1), [("599545", 3, 0), ("111005", 0, 3)])
    _asiento(date(2026, 3, 2), [("599505", 8, 0), ("111005", 0, 8)])
    tablas = _tablas()
    impuestos = next(t for n, t in tablas.items() if n.startswith("Nota 8."))
    textos = [celdas[1] or celdas[0] for _e, celdas in impuestos["filas"]]
    assert not any(estilo == exportar.TOTAL for estilo, _c in impuestos["filas"])
    assert [c[2] for e, c in impuestos["filas"] if e == exportar.SUBTOTAL] == [D("90"), D("40")]
    assert textos[0] == "Impuestos por pagar (pasivo)"
    gastos = next(t for n, t in tablas.items() if n.startswith("Nota 16."))
    assert [c[2] for e, c in gastos["filas"] if e == exportar.SUBTOTAL] == [D("3"), D("8")]
    assert [c[2] for e, c in gastos["filas"] if e == exportar.TOTAL] == [D("11")]
    for formato in ("xlsx", "pdf"):
        assert exportar.exportar(FIN, formato)[0]


@si_falta(EEFF_PRESENTADOS)
def test_el_balance_y_el_patrimonio_dicen_de_donde_sale_el_comparativo():
    _apertura()
    balance = ef.situacion_financiera(FIN, date(2025, 12, 31))
    assert any(
        "saldos iniciales" in a and "columna comparativa" in a for a in balance["advertencias"]
    )
    patrimonio = ef.cambios_patrimonio(INICIO, FIN)
    assert any("El saldo inicial" in a for a in patrimonio["advertencias"])
    # El comparativo del flujo termina en esa apertura: no se presenta como si todo saliera de lo firmado.
    flujo = ef.flujo_efectivo(INICIO, FIN)
    assert any("combina los estados financieros PRESENTADOS" in a for a in flujo["advertencias"])
    assert any("El balance final de la columna comparativa" in a for a in flujo["advertencias"])
    # Estas cifras no son las presentadas de 2025: se dice en que difieren en vez de darlas por firmadas.
    assert any("difiere de los estados presentados" in a for a in balance["advertencias"])


@pytest.mark.parametrize(
    ("cuenta", "linea", "es_activo"),
    [
        ("130505", "var_cuentas_por_cobrar", True),
        ("143505", "var_inventarios", True),
        ("135515", "var_otros_activos_corrientes", True),
        ("120505", "var_inversiones", True),
        ("220505", "var_cuentas_por_pagar", False),
        ("240405", "var_impuestos", False),
        ("250505", "var_beneficios_empleados", False),
        ("281505", "var_otros_pasivos_corrientes", False),
        ("210505", "var_obligaciones_financieras", False),
    ],
)
def test_cada_variacion_del_flujo_es_el_cambio_de_su_rubro(cuenta, linea, es_activo):
    _apertura()
    # Sube el rubro contra el banco: un activo consume efectivo y un pasivo lo aporta.
    debito, credito = (cuenta, "111005") if es_activo else ("111005", cuenta)
    _asiento(date(2026, 4, 1), [(debito, 40, 0), (credito, 0, 40)])

    r = ef.flujo_efectivo(INICIO, FIN, comparativo=False)

    movidas = {clave: valor for clave, valor in _lineas(r).items() if valor}
    assert movidas == {linea: D("-40") if es_activo else D("40")}
    assert r["verificacion"]["cuadra"] is True
