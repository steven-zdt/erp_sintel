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

from apps.bancos.models import CuentaBancaria, ExtractoBancario
from apps.contabilidad.models import AsientoContable, MovimientoContable, PeriodoContable
from apps.contabilidad.services import estados_financieros as ef
from apps.contabilidad.services import informe_service, periodo_service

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

    # La cartera comercial va aparte de los saldos fiscales: el saldo a favor de la DIAN (1355) tiene su propio
    # rubro "Activos por Impuestos Corrientes" y ya no infla la cartera de clientes.
    cxc = _linea(r, "cuentas_por_cobrar")
    assert (
        cxc["valor"],
        cxc["valor_anterior"],
        cxc["variacion_absoluta"],
        cxc["variacion_relativa"],
    ) == (
        D("82114606.00"),
        # El comparativo 2024 sale de los estados presentados, que NO separaban los saldos fiscales: por eso su
        # cartera sigue incluyendo los 67.000 del saldo a favor de la DIAN.
        D("40738020.00"),
        D("41376586.00"),
        D("101.57"),
    )
    fiscales = _linea(r, "activos_impuestos_corrientes")
    assert (fiscales["valor"], fiscales["valor_anterior"]) == (D("67000.00"), D("0.00"))
    assert cxc["porcentaje"] == D("57.80")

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
    # Los estados firmados de 2025 presentaron 55.632.134,00 de administracion y 37.088.089,04 de ventas, pero las
    # cuentas de ese "gasto de ventas" (5145 pensiones, 5155 gastos medicos, 5195 otros gastos de personal) son de
    # ADMINISTRACION en este catalogo: desde el plan v2 (H-17) el libro las clasifica ahi y la linea de ventas queda
    # vacia. El comparativo presentado conserva su cifra firmada (viene de eeff_presentados.json).
    assert v["gastos_administracion"] == D("55632134.00") + D("37088089.04")
    assert v["gastos_ventas"] == D("0.00")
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
    assert cuentas == {"130505": D("82114606.00")}
    assert (
        "valor_anterior" in _linea(r, "efectivo")
        and _linea(r, "efectivo")["valor_anterior"] is None
    )
    er = ef.estado_resultados(date(2025, 1, 1), date(2025, 12, 31), detalle=True)
    # Las cuentas de personal (51) van a administracion: en este catalogo ninguna cuenta es gasto de la funcion ventas.
    administracion = next(f for f in er["lineas"] if f["clave"] == "gastos_administracion")
    assert {c["codigo"] for c in administracion["cuentas"]} >= {
        "514505",
        "515505",
        "519530",
        "519560",
        "519565",
        "519570",
        "519595",
    }
    assert next(f for f in er["lineas"] if f["clave"] == "gastos_ventas")["cuentas"] == []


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


# ------------------------------------------------------------------ flujo de efectivo (fase B)
def _flujo(r):
    lineas = {f["clave"]: f for a in r["actividades"] for f in a["lineas"]}
    totales = {a["clave"]: a["total"] for a in r["actividades"]}
    return lineas, totales


def test_el_flujo_de_efectivo_es_el_cambio_real_de_caja_de_2025(datos_2025):
    """El PDF presenta como flujo neto el saldo final de caja (13.246.522); el cambio real es -27.047.029."""
    r = ef.flujo_efectivo(date(2025, 1, 1), date(2025, 12, 31))
    lineas, totales = _flujo(r)
    assert lineas["utilidad_ejercicio"]["valor"] == UTILIDAD_2025
    assert lineas["depreciacion_amortizacion"]["valor"] == D("0.00")
    # Variaciones, no saldos: la cartera subio 41.443.586 (consume caja) y los inventarios no cambiaron.
    assert lineas["var_cuentas_por_cobrar"]["valor"] == D("-41376586.00")
    # Los 67.000 de saldo a favor de la DIAN ya no van en la cartera sino en los otros activos corrientes.
    assert lineas["var_otros_activos_corrientes"]["valor"] == D("-67000.00")
    assert lineas["var_inventarios"]["valor"] == D("0.00")
    assert lineas["var_cuentas_por_pagar"]["valor"] == D("1190000.00")
    assert lineas["var_impuestos"]["valor"] == D("-7207911.00")
    assert lineas["var_beneficios_empleados"]["valor"] == D("5503653.00")
    assert totales["OPERACION"]["valor"] == D("8207465.01")
    assert lineas["adquisicion_ppe"]["valor"] == D("-14124520.00")
    assert lineas["var_otros_activos_no_corrientes"]["valor"] == D("110066.00")
    assert totales["INVERSION"]["valor"] == D("-14014454.00")
    # Lo que el patrimonio cambio por encima de la utilidad: el reparto de la utilidad de 2024 y otros ajustes.
    assert lineas["distribucion_utilidades"]["valor"] == D("-21240040.01")
    assert lineas["aportes_patrimonio"]["valor"] == D("0.00")
    resumen = r["resumen"]
    assert resumen["flujo_neto"]["valor"] == D("-27047029.00")
    assert (resumen["efectivo_inicial"]["valor"], resumen["efectivo_final"]["valor"]) == (
        D("40293551.00"),
        D("13246522.00"),
    )
    assert r["verificacion"] == {"cuadra": True, "diferencia": D("0.00")}


def test_el_comparativo_del_flujo_tambien_cuadra(datos_2025):
    r = ef.flujo_efectivo(date(2025, 1, 1), date(2025, 12, 31))
    assert (r["comparar_inicio"], r["comparar_fin"]) == ("2024-01-01", "2024-12-31")
    resumen = r["resumen"]
    # En 2024 la caja pasa de 0 (no hay datos antes de la apertura) a 40.293.551.
    assert resumen["efectivo_final"]["valor_anterior"] == D("40293551.00")
    assert resumen["flujo_neto"]["valor_anterior"] == D("40293551.00")
    assert resumen["flujo_neto"]["variacion_absoluta"] == D("-67340580.00")
    sin = ef.flujo_efectivo(date(2025, 1, 1), date(2025, 12, 31), comparativo=False)
    assert sin["comparar_inicio"] is None and sin["resumen"]["flujo_neto"]["valor_anterior"] is None


def test_la_depreciacion_se_suma_a_la_utilidad_y_la_compra_de_activos_la_descuenta():
    """Compra de un activo por 1.000 y depreciacion de 100: la caja baja 1.000, no 1.100 ni 900."""
    _asiento(date(2025, 2, 1), [("152405", D("1000"), D(0)), ("111005", D(0), D("1000"))])
    # Las cuentas de depreciacion de este catalogo: gasto 5905xx y depreciacion acumulada 1592xx (no 5160, que aqui es
    # "Capacitacion al personal" y si mueve caja).
    _asiento(date(2025, 3, 1), [("590515", D("100"), D(0)), ("159215", D(0), D("100"))])
    r = ef.flujo_efectivo(date(2025, 1, 1), date(2025, 12, 31), comparativo=False)
    lineas, _ = _flujo(r)
    assert lineas["utilidad_ejercicio"]["valor"] == D("-100.00")
    assert lineas["depreciacion_amortizacion"]["valor"] == D("100.00")
    assert lineas["adquisicion_ppe"]["valor"] == D("-1000.00")
    assert r["resumen"]["flujo_neto"]["valor"] == D("-1000.00")
    assert r["verificacion"]["cuadra"] is True


def test_un_prestamo_y_un_aporte_son_actividades_de_financiacion():
    _asiento(date(2025, 2, 1), [("111005", D("5000"), D(0)), ("210505", D(0), D("5000"))])
    _asiento(date(2025, 2, 2), [("111005", D("2000"), D(0)), ("310505", D(0), D("2000"))])
    r = ef.flujo_efectivo(date(2025, 1, 1), date(2025, 12, 31), comparativo=False)
    lineas, totales = _flujo(r)
    assert lineas["var_obligaciones_financieras"]["valor"] == D("5000.00")
    assert lineas["aportes_patrimonio"]["valor"] == D("2000.00")
    assert totales["FINANCIACION"]["valor"] == D("7000.00") == r["resumen"]["flujo_neto"]["valor"]
    assert r["verificacion"]["cuadra"] is True


def test_la_api_del_flujo_de_efectivo(api_admin, datos_2025):
    ok = api_admin.get(
        f"{BASE}reporte-flujo-efectivo/?fecha_inicio=2025-01-01&fecha_fin=2025-12-31"
    )
    assert ok.status_code == 200
    cuerpo = ok.json()
    assert cuerpo["resumen"]["flujo_neto"]["valor"] == "-27047029.00"
    assert cuerpo["verificacion"]["cuadra"] is True
    assert [a["clave"] for a in cuerpo["actividades"]] == ["OPERACION", "INVERSION", "FINANCIACION"]
    assert api_admin.get(f"{BASE}reporte-flujo-efectivo/").status_code in (400, 422)


# ------------------------------------------------------------------ notas (fase C)
def _nota(r, numero):
    return next(n for n in r["notas"] if n["numero"] == numero)


def test_las_notas_salen_de_las_cuentas_y_concilian_con_los_estados(datos_2025):
    r = ef.notas_estados_financieros(date(2025, 12, 31))
    assert [n["numero"] for n in r["notas"]] == [2, *range(3, 17)]  # sin empresa no hay nota 1
    esperado = {
        3: "13246522.00",
        4: "82114606.00",
        5: "16026000.00",
        6: "30617920.00",
        7: "2190000.00",
        9: "7800000.00",
        12: "267779000.70",
        13: "122000768.65",
        # Nota 14 administracion: incluye lo que 2025 presento como gasto de ventas (ver H-17 arriba); nota 15 vacia.
        14: "92720223.04",
        15: "0.00",
        16: "2498700.00",  # gastos financieros 1.700.000 + otros gastos 798.700
    }
    for numero, total in esperado.items():
        nota = _nota(r, numero)
        assert nota["total"]["valor"] == D(total), numero
        # Cada nota concilia: sus filas suman su total (a diferencia de la nota 8 del PDF, que sumaba 8.482.000).
        assert sum(f["valor"] for f in nota["filas"]) == nota["total"]["valor"], numero
    # La nota 8 no suma lo que se debe con los saldos a favor (1355): un bloque y un subtotal por cada lado.
    pasivo, activo = _nota(r, 8)["bloques"]
    assert _nota(r, 8)["total"] is None
    assert (pasivo["total"]["valor"], activo["total"]["valor"]) == (D("7910000.00"), D("67000.00"))
    financieros, otros = _nota(r, 16)["bloques"]
    assert (financieros["total"]["valor"], otros["total"]["valor"]) == (
        D("1700000.00"),
        D("798700.00"),
    )
    # La nota 10 incluye el resultado del ejercicio: capital 25.000.000 + acumuladas 49.006.738,99 + utilidad del año.
    # Su total DEBE ser el patrimonio del estado de situacion financiera (si no, la nota no concilia con el balance).
    assert _nota(r, 10)["total"]["valor"] == D("74006738.99") + UTILIDAD_2025
    assert (
        _nota(r, 10)["total"]["valor"]
        == ef.situacion_financiera(date(2025, 12, 31))["totales"]["total_patrimonio"]["valor"]
    )
    assert _nota(r, 11)["total"]["valor"] == UTILIDAD_2025
    utilidad = next(f for f in _nota(r, 11)["filas"] if f["codigo"] == "utilidad_neta")
    assert utilidad["valor"] == UTILIDAD_2025
    # Comparativo por cuenta.
    efectivo = _nota(r, 3)["filas"][0]
    assert (efectivo["codigo"], efectivo["valor"], efectivo["valor_anterior"]) == (
        "111005",
        D("13246522.00"),
        D("40293551.00"),
    )
    assert _nota(r, 6)["total"]["valor_anterior"] == D("16493400.00")


def test_la_nota_4_trae_la_cartera_por_tercero(datos_2025):
    foco = {
        "tercero_nit": "900860947",
        "tercero_razon_social": "FOCUS ELECTRONIC SECURITY SYSTEM S.A.S",
    }
    compra = _asiento(
        date(2025, 12, 30), [("130505", D("1500"), D(0)), ("111005", D(0), D("1500"))]
    )
    abono = _asiento(date(2025, 12, 31), [("111005", D("500"), D(0)), ("130505", D(0), D("500"))])
    for asiento in (compra, abono):
        MovimientoContable.objects.filter(asiento=asiento, cuenta_codigo="130505").update(**foco)
    terceros = _nota(ef.notas_estados_financieros(date(2025, 12, 31)), 4)["terceros"]
    por_nit = {t["nit"]: t["valor"] for t in terceros}
    assert por_nit["900860947"] == D("1000.00")  # 1.500 - 500 con ese tercero
    # Lo que no tiene tercero asignado se ve aparte: la tabla suma toda la cuenta 1305, no se pierde nada.
    assert por_nit[""] == D("82114606.00")
    assert sum(por_nit.values()) == D("82115606.00")


def test_las_notas_1_y_2_son_texto_con_los_datos_de_la_empresa(empresa, datos_2025):
    r = ef.notas_estados_financieros(date(2025, 12, 31), comparativo=False)
    nota1, nota2 = _nota(r, 1), _nota(r, 2)
    assert nota1["tipo"] == nota2["tipo"] == "TEXTO"
    assert empresa.razon_social in nota1["texto"] and empresa.nit in nota1["texto"]
    assert "01/01/2025" in nota1["texto"] and "31/12/2025" in nota1["texto"]
    assert "NIIF" in nota2["texto"]
    assert _nota(r, 3)["total"]["valor_anterior"] is None


def test_la_api_de_las_notas(api_admin, datos_2025):
    ok = api_admin.get(f"{BASE}reporte-notas-estados-financieros/?corte=2025-12-31")
    assert ok.status_code == 200
    cuerpo = ok.json()
    assert cuerpo["periodo"] == {"inicio": "2025-01-01", "fin": "2025-12-31"}
    assert next(n for n in cuerpo["notas"] if n["numero"] == 12)["total"]["valor"] == "267779000.70"
    assert api_admin.get(f"{BASE}reporte-notas-estados-financieros/").status_code in (400, 422)


# --- Exportacion a Excel y PDF --------------------------------------------------------------------------------------
def test_la_exportacion_a_excel_trae_las_mismas_cifras(empresa, datos_2025):
    import io

    from openpyxl import load_workbook

    from apps.contabilidad.services import estados_financieros_export as exp

    contenido, mime, nombre = exp.exportar(date(2025, 12, 31), "xlsx")
    assert nombre == "Estados_financieros_2025-12-31.xlsx" and "spreadsheetml" in mime
    libro = load_workbook(io.BytesIO(contenido))
    assert len(libro.sheetnames) >= 4
    valores = {c.value for hoja in libro for fila in hoja.iter_rows() for c in fila}
    assert 13246522 in valores or float(13246522) in valores or D("13246522") in valores


def test_la_api_descarga_excel_y_pdf(api_admin, datos_2025):
    xlsx = api_admin.get(f"{BASE}reporte-estados-financieros-export/?corte=2025-12-31&formato=xlsx")
    assert xlsx.status_code == 200
    assert xlsx.content[:2] == b"PK" and "attachment" in xlsx["Content-Disposition"]
    pdf = api_admin.get(
        f"{BASE}reporte-estados-financieros-export/?corte=2025-12-31&formato=pdf&sin_comparativo=true"
    )
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    malo = api_admin.get(f"{BASE}reporte-estados-financieros-export/?corte=2025-12-31&formato=doc")
    assert malo.status_code in (400, 422)
    assert api_admin.get(f"{BASE}reporte-estados-financieros-export/").status_code in (400, 422)


def test_la_api_del_paquete_trae_las_tablas_para_la_pantalla(api_admin, empresa, datos_2025):
    r = api_admin.get(f"{BASE}reporte-estados-financieros/?corte=2025-12-31")
    assert r.status_code == 200
    cuerpo = r.json()
    assert cuerpo["corte"] == "2025-12-31" and cuerpo["empresa"] == empresa.razon_social
    titulos = [t["titulo"] for t in cuerpo["tablas"]]
    # Sin un periodo contable CERRADO que contenga el corte el paquete abre con el rotulo de preliminar, para que la
    # advertencia viaje dentro del documento; los cuatro estados van detras, en su orden.
    assert cuerpo["informe"]["definitivo"] is False
    assert titulos[0] == cuerpo["informe"]["etiqueta"]
    assert titulos[1:5] == [
        "Estado de Situación Financiera",
        "Estado de Resultados",
        "Estado de Cambios en el Patrimonio",
        "Estado de Flujos de Efectivo",
    ]
    assert titulos[5].startswith("Nota 1.")
    esf = cuerpo["tablas"][1]
    assert len(esf["filas"][0][1]) == len(esf["columnas"])
    assert api_admin.get(f"{BASE}reporte-estados-financieros/").status_code in (400, 422)


def test_el_paquete_rotula_preliminar_mientras_el_periodo_no_este_cerrado(
    api_admin, empresa, datos_2025
):
    """El rotulo lo decide el periodo del corte, no quien imprime: PRELIMINAR mientras siga abierto."""
    periodo = PeriodoContable.objects.create(
        periodo="2025-12", fecha_inicio=date(2025, 12, 1), fecha_fin=date(2025, 12, 31)
    )
    cuerpo = api_admin.get(f"{BASE}reporte-estados-financieros/?corte=2025-12-31").json()
    assert cuerpo["informe"]["estado"] == "PRELIMINAR"
    assert cuerpo["informe"]["definitivo"] is False
    assert cuerpo["tablas"][0]["titulo"] == cuerpo["informe"]["etiqueta"]
    assert "ABIERTO" in cuerpo["informe"]["aviso"]

    periodo.estado = "CERRADO"
    periodo.save(update_fields=["estado"])
    # El informe solo puede aprobarse con bancos conciliado: extracto igual al libro al corte
    cuenta = CuentaBancaria.objects.create(
        nombre="Principal", banco="Banco", tipo="AHORROS", numero="1"
    )
    saldo = periodo_service.saldo_bancos(date(2025, 12, 31))
    ExtractoBancario.objects.create(cuenta=cuenta, anio=2025, mes=12, saldo_final=saldo)
    cuerpo = api_admin.get(f"{BASE}reporte-estados-financieros/?corte=2025-12-31").json()
    # Cerrado ya no basta: falta la aprobacion registrada (auditoria CTB-09)
    assert cuerpo["informe"]["definitivo"] is False
    assert cuerpo["informe"]["etiqueta"].endswith("PENDIENTE DE APROBACIÓN")

    informe_service.aprobar(periodo.id, {"preparado_por": "Contadora"})
    cuerpo = api_admin.get(f"{BASE}reporte-estados-financieros/?corte=2025-12-31").json()
    assert cuerpo["informe"]["definitivo"] is True
    # El paquete siempre abre con los rotulos y sigue con el estado de situacion financiera.
    assert cuerpo["tablas"][0]["titulo"] == "ESTADOS FINANCIEROS AL 31/12/2025"
    assert cuerpo["tablas"][1]["titulo"] == "Estado de Situación Financiera"
