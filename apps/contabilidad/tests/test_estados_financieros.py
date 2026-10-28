"""
Estados financieros NIIF generados desde la contabilidad (Estado de Situacion Financiera y Estado de Resultados).

La prueba central reproduce, con asientos, los estados de SINTEL TECNOLOGY SAS a Dic-2025 vs Dic-2024 (los PDF de
`SINTEL_2026/ESTADOS FINANCIEROS`) y verifica que el ERP genera los mismos rubros, porcentajes y variaciones.
Diferencias de centavos con el PDF: el PDF presenta utilidad 50.165.308,74 y acumuladas 49.006.739,05 (no cuadra por
0,21); aqui la utilidad sale de los rubros (50.165.309,01) y las acumuladas cuadran el balance (49.006.738,99).
"""

from datetime import date
from decimal import Decimal

import pytest

from apps.contabilidad.models import AsientoContable, MovimientoContable
from apps.contabilidad.services import estados_financieros as ef

pytestmark = pytest.mark.django_db

D = Decimal
BASE = "/api/v1/contabilidad/asientos-contables/"
_contador = iter(range(1, 10_000))

# --- saldos al 31-dic-2024 ({cuenta: valor en su naturaleza}) ------------------------------------------------------
SALDOS_2024 = {
    "111005": D("40293551"),  # efectivo
    "130505": D("40738020"),  # clientes
    "143505": D("16026000"),  # inventarios
    "152405": D("16493400"),  # propiedad planta y equipo
    "171005": D("110066"),  # activo por impuesto diferido
    "220505": D("1000000"),  # proveedores
    "240801": D("15117911"),  # impuestos por pagar
    "251005": D("2296347"),  # beneficios a empleados
    "310505": D("25000000"),  # capital
    "370505": D("49840000"),  # ganancias acumuladas
    "360505": D("20406779"),  # utilidad del ejercicio 2024 (ya cerrada)
}
# --- saldos al 31-dic-2025 -----------------------------------------------------------------------------------------
RESULTADO_2025 = {  # (cuenta, valor): ingresos al haber; costos y gastos al debe
    "413501": D("267779000.70"),
    "613501": D("122000768.65"),
    # administracion
    "510506": D("49458000"),
    "531505": D("2820000"),
    "534005": D("440834"),
    "513525": D("996000"),
    "580505": D("1917300"),
    # ventas
    "519530": D("230000"),
    "519560": D("870000"),
    "519565": D("1210289.04"),
    "514505": D("1232000"),
    "515505": D("202600"),
    "519570": D("653400"),
    "519595": D("32689800"),
    # financieros, otros e impuesto
    "599545": D("1700000"),
    "594015": D("798700"),
    "530505": D("394000"),
}
UTILIDAD_2025 = D("50165309.01")
SALDOS_2025 = {
    "111005": D("13246522"),
    "130505": D("82114606"),
    "135515": D("67000"),  # saldo a favor DIAN (anticipo de impuestos: cuenta por cobrar)
    "143505": D("16026000"),
    "152405": D("30617920"),
    "171005": D("0"),
    "220505": D("2190000"),
    "240801": D("7910000"),
    "251005": D("7800000"),
    "310505": D("25000000"),
    "370505": D("49006738.99"),  # cuadra el balance
    "360505": D("0"),
}
DEBITO = ("1",)


def _asiento(fecha, lineas, estado="APROBADO"):
    """lineas: [(cuenta, debe, haber)]"""
    asiento = AsientoContable.objects.create(
        numero=f"EF-{next(_contador)}",
        fecha=fecha,
        descripcion="prueba estados financieros",
        estado=estado,
    )
    for cuenta, debe, haber in lineas:
        MovimientoContable.objects.create(
            asiento=asiento, cuenta_codigo=cuenta, debe=debe, haber=haber
        )
    return asiento


@pytest.fixture
def datos_2025():
    """Asiento de apertura a Dic-2024 y asiento de movimientos de 2025 que lleva las cuentas a los saldos de Dic-2025."""
    apertura = [(c, v, D(0)) if c[0] == "1" else (c, D(0), v) for c, v in SALDOS_2024.items()]
    assert sum(d for _, d, _ in apertura) == sum(h for _, _, h in apertura)
    _asiento(date(2024, 12, 31), apertura)

    lineas = []
    for cuenta in sorted(set(SALDOS_2024) | set(SALDOS_2025)):
        delta = SALDOS_2025.get(cuenta, D(0)) - SALDOS_2024.get(cuenta, D(0))
        if not delta:
            continue
        es_debito = cuenta[0] == "1"
        if (delta > 0) == es_debito:
            lineas.append((cuenta, abs(delta), D(0)))
        else:
            lineas.append((cuenta, D(0), abs(delta)))
    for cuenta, valor in RESULTADO_2025.items():
        lineas.append((cuenta, D(0), valor) if cuenta[0] == "4" else (cuenta, valor, D(0)))
    debe = sum(d for _, d, _ in lineas)
    haber = sum(h for _, _, h in lineas)
    assert debe == haber, f"el asiento de prueba no cuadra: {debe - haber}"
    _asiento(date(2025, 12, 31), lineas)


def _linea(reporte, clave):
    for seccion in reporte["secciones"]:
        for fila in seccion["lineas"]:
            if fila["clave"] == clave:
                return fila
    raise KeyError(clave)


def test_la_situacion_financiera_reproduce_los_estados_de_2025(datos_2025):
    r = ef.situacion_financiera(date(2025, 12, 31))
    assert (r["corte"], r["corte_comparativo"]) == ("2025-12-31", "2024-12-31")
    assert r["verificacion"] == {"cuadra": True, "diferencia": D("0.00")}

    efectivo = _linea(r, "efectivo")
    assert (efectivo["valor"], efectivo["valor_anterior"]) == (D("13246522.00"), D("40293551.00"))
    assert (
        efectivo["porcentaje"],
        efectivo["variacion_absoluta"],
        efectivo["variacion_relativa"],
    ) == (
        D("9.32"),
        D("-27047029.00"),
        D("-67.12"),
    )
    assert efectivo["nota"] == 3

    cxc = _linea(r, "cuentas_por_cobrar")  # incluye el saldo a favor de la DIAN (cuenta 1355)
    assert (
        cxc["valor"],
        cxc["valor_anterior"],
        cxc["variacion_absoluta"],
        cxc["variacion_relativa"],
    ) == (
        D("82181606.00"),
        D("40738020.00"),
        D("41443586.00"),
        D("101.73"),
    )
    assert cxc["porcentaje"] == D("57.85")

    inventarios = _linea(r, "inventarios")
    assert (
        inventarios["valor"],
        inventarios["variacion_absoluta"],
        inventarios["variacion_relativa"],
    ) == (
        D("16026000.00"),
        D("0.00"),
        D("0.00"),
    )
    ppe = _linea(r, "propiedades_planta_equipo")
    assert (ppe["valor"], ppe["valor_anterior"], ppe["porcentaje"]) == (
        D("30617920.00"),
        D("16493400.00"),
        D("21.55"),
    )

    t = r["totales"]
    assert t["total_activos"]["valor"] == D("142072048.00") and t["total_activos"][
        "valor_anterior"
    ] == D("113661037.00")
    assert t["total_activos"]["variacion_relativa"] == D("25.00")
    assert t["total_pasivos"]["valor"] == D("17900000.00") and t["total_pasivos"][
        "valor_anterior"
    ] == D("18414258.00")
    assert t["total_patrimonio"]["valor"] == D("124172048.00")
    assert t["total_pasivos_patrimonio"]["valor"] == t["total_activos"]["valor"]

    # Pasivos: porcentaje sobre el total de pasivos; patrimonio: sobre el total de patrimonio.
    assert _linea(r, "cuentas_por_pagar")["porcentaje"] == D("12.23")
    assert _linea(r, "pasivos_impuestos_corrientes")["valor"] == D("7910000.00")
    assert _linea(r, "beneficios_empleados")["porcentaje"] == D("43.58")
    assert _linea(r, "capital_emitido")["porcentaje"] == D("20.13")
    ejercicio = _linea(r, "ganancias_ejercicio")
    assert (ejercicio["valor"], ejercicio["valor_anterior"], ejercicio["porcentaje"]) == (
        UTILIDAD_2025,
        D("20406779.00"),
        D("40.40"),
    )
    assert _linea(r, "ganancias_acumuladas")["valor_anterior"] == D("49840000.00")


def test_el_estado_de_resultados_reproduce_el_de_2025(datos_2025):
    r = ef.estado_resultados(date(2025, 1, 1), date(2025, 12, 31))
    v = {f["clave"]: f["valor"] for f in r["lineas"]}
    assert v["ingresos_ordinarios"] == D("267779000.70")
    assert v["costo_ventas"] == D("122000768.65")
    assert v["utilidad_bruta"] == D("145778232.05")
    assert v["gastos_administracion"] == D("55632134.00")
    assert v["gastos_ventas"] == D("37088089.04")
    assert v["gastos_financieros"] == D("1700000.00")
    assert v["otros_gastos"] == D("798700.00")
    assert v["impuesto_renta"] == D("394000.00")
    assert v["utilidad_neta"] == UTILIDAD_2025 == r["utilidad_neta"]
    # Notas de los estados de 2025: 12 ingresos, 13 costo, 14 administracion, 15 ventas, 16 financieros y otros.
    notas = {f["clave"]: f["nota"] for f in r["lineas"] if f["tipo"] == "rubro"}
    assert (
        notas["ingresos_ordinarios"],
        notas["costo_ventas"],
        notas["gastos_administracion"],
    ) == (12, 13, 14)
    assert (notas["gastos_ventas"], notas["gastos_financieros"], notas["otros_gastos"]) == (
        15,
        16,
        16,
    )
    # La utilidad del estado de resultados es la que presenta el balance.
    balance = ef.situacion_financiera(date(2025, 12, 31), comparativo=False)
    assert _linea(balance, "ganancias_ejercicio")["valor"] == r["utilidad_neta"]
    # Sin movimientos en 2024 el comparativo es cero y la variacion relativa no se calcula.
    ingresos = next(f for f in r["lineas"] if f["clave"] == "ingresos_ordinarios")
    assert ingresos["valor_anterior"] == D("0.00") and ingresos["variacion_relativa"] is None
    assert ingresos["porcentaje_ingresos"] == D("100.00")


def test_solo_cuentan_los_asientos_aprobados(datos_2025):
    _asiento(
        date(2025, 11, 1),
        [("111005", D("999999"), D(0)), ("413501", D(0), D("999999"))],
        estado="BORRADOR",
    )
    r = ef.situacion_financiera(date(2025, 12, 31))
    assert _linea(r, "efectivo")["valor"] == D("13246522.00")
    assert r["verificacion"]["cuadra"] is True


def test_los_resultados_sin_cerrar_pasan_a_ganancias_segun_el_año():
    _asiento(date(2024, 6, 1), [("111005", D("1000"), D(0)), ("413501", D(0), D("1000"))])
    del_2024 = ef.situacion_financiera(date(2024, 12, 31), comparativo=False)
    assert _linea(del_2024, "ganancias_ejercicio")["valor"] == D("1000.00")
    assert _linea(del_2024, "ganancias_acumuladas")["valor"] == D("0.00")
    del_2025 = ef.situacion_financiera(date(2025, 6, 30), comparativo=False)
    assert _linea(del_2025, "ganancias_ejercicio")["valor"] == D("0.00")
    assert _linea(del_2025, "ganancias_acumuladas")["valor"] == D("1000.00")
    assert del_2025["verificacion"]["cuadra"] is True


def test_una_cuenta_sin_rubro_cae_al_de_su_clase_y_se_avisa():
    _asiento(date(2025, 3, 1), [("111005", D("500"), D(0)), ("220505", D(0), D("500"))])
    _asiento(date(2025, 3, 2), [("199905", D("70"), D(0)), ("111005", D(0), D("70"))])
    r = ef.situacion_financiera(date(2025, 3, 31), comparativo=False, detalle=True)
    assert _linea(r, "otros_activos")["valor"] == D("70.00")
    assert any("199905" in aviso for aviso in r["advertencias"])
    assert r["verificacion"]["cuadra"] is True  # nunca se pierde un saldo


def test_el_detalle_lista_las_cuentas_de_cada_rubro(datos_2025):
    r = ef.situacion_financiera(date(2025, 12, 31), comparativo=False, detalle=True)
    cuentas = {c["codigo"]: c["valor"] for c in _linea(r, "cuentas_por_cobrar")["cuentas"]}
    assert cuentas == {"130505": D("82114606.00"), "135515": D("67000.00")}
    assert (
        "valor_anterior" in _linea(r, "efectivo")
        and _linea(r, "efectivo")["valor_anterior"] is None
    )
    er = ef.estado_resultados(date(2025, 1, 1), date(2025, 12, 31), detalle=True)
    ventas = next(f for f in er["lineas"] if f["clave"] == "gastos_ventas")
    assert {c["codigo"] for c in ventas["cuentas"]} == {
        "514505",
        "515505",
        "519530",
        "519560",
        "519565",
        "519570",
        "519595",
    }


def test_la_api_entrega_los_estados_y_valida_los_parametros(api_admin, api_visor, datos_2025):
    ok = api_admin.get(f"{BASE}reporte-situacion-financiera/?corte=2025-12-31")
    assert ok.status_code == 200
    cuerpo = ok.json()
    assert cuerpo["verificacion"]["cuadra"] is True
    assert (
        cuerpo["totales"]["total_activos"]["valor"] == "142072048.00"
    )  # los importes viajan como texto
    assert {s["clave"] for s in cuerpo["secciones"]} >= {"ACTIVO_CORRIENTE", "PATRIMONIO"}

    sin = api_admin.get(
        f"{BASE}reporte-situacion-financiera/?corte=2025-12-31&sin_comparativo=true"
    ).json()
    assert sin["corte_comparativo"] is None

    er = api_admin.get(
        f"{BASE}reporte-estado-resultados-niif/?fecha_inicio=2025-01-01&fecha_fin=2025-12-31"
    )
    assert er.status_code == 200 and er.json()["utilidad_neta"] == "50165309.01"

    assert api_admin.get(f"{BASE}reporte-situacion-financiera/").status_code in (400, 422)
    malo = api_admin.get(
        f"{BASE}reporte-estado-resultados-niif/?fecha_inicio=2025-12-31&fecha_fin=2025-01-01"
    )
    assert malo.status_code in (400, 422)
    solo_uno = api_admin.get(
        f"{BASE}reporte-estado-resultados-niif/?fecha_inicio=2025-01-01&fecha_fin=2025-12-31&comparar_inicio=2024-01-01"
    )
    assert solo_uno.status_code in (400, 422)
    assert api_visor.get(f"{BASE}reporte-situacion-financiera/?corte=2025-12-31").status_code == 200
