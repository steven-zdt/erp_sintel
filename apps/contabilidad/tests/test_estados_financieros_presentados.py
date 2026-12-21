"""
Estados financieros con anos sin libro (2026-11-18): antes del corte de saldos iniciales el ERP solo tiene la apertura,
asi que los comparativos 2024, el estado de resultados 2025 y sus notas salen de los estados PRESENTADOS y firmados
(`apps/contabilidad/data/eeff_presentados.json`). Solo si el libro no tiene historia propia: nunca se mezclan.
Tambien cubre el cierre de la clase 36: la utilidad de un ano anterior se presenta como acumulada.
"""

from datetime import date
from decimal import Decimal

import pytest

from apps.contabilidad.models import AsientoContable, MovimientoContable
from apps.contabilidad.services import estados_financieros as ef
from tests.datos_privados import EEFF_PRESENTADOS, si_falta

pytestmark = [pytest.mark.django_db, si_falta(EEFF_PRESENTADOS)]
D = Decimal

# La apertura real del stack (asiento 270) y la reclasificacion de la utilidad 2025 (asiento 1600).
APERTURA = [
    ("111005", "13246522.00", "0"),
    ("130505", "82114606.00", "0"),
    ("135515", "67000.00", "0"),
    ("143505", "16026000.00", "0"),
    ("152405", "30617920.00", "0"),
    ("220505", "0", "2190000.00"),
    ("240801", "0", "7910000.00"),
    ("251005", "0", "7800000.00"),
    ("310505", "0", "25000000.00"),
    ("370505", "0", "99172048.00"),
]
RECLASIFICACION = [("370505", "50165308.74", "0"), ("360505", "0", "50165308.74")]


def _asiento(fecha, lineas, numero):
    asiento = AsientoContable.objects.create(
        numero=f"EFP-{numero}", fecha=fecha, descripcion="prueba presentados", estado="APROBADO"
    )
    for cuenta, debe, haber in lineas:
        MovimientoContable.objects.create(
            asiento=asiento, cuenta_codigo=cuenta, debe=D(debe), haber=D(haber)
        )


@pytest.fixture
def apertura_real():
    _asiento(date(2025, 12, 31), APERTURA, "AP")
    _asiento(date(2025, 12, 31), RECLASIFICACION, "RECL")


def _lineas_esf(r):
    return {fila["clave"]: fila for s in r["secciones"] for fila in s["lineas"]}


def test_esf_2025_igual_al_firmado_con_comparativo_2024_presentado(apertura_real):
    r = ef.situacion_financiera(date(2025, 12, 31))
    assert r["fuentes"] == {"actual": "ERP", "comparativo": "PRESENTADO"}
    lin = _lineas_esf(r)
    assert lin["ganancias_ejercicio"]["valor"] == D("50165308.74")
    assert lin["ganancias_acumuladas"]["valor"] == D(
        "49006739.26"
    )  # el PDF: 49.006.739,05 (no cuadra por 0,21)
    assert lin["efectivo"]["valor_anterior"] == D("40293551.11")
    assert lin["ganancias_ejercicio"]["valor_anterior"] == D("20406779.05")
    assert lin["efectivo"]["variacion_absoluta"] == D("-27047029.11")
    assert r["verificacion"]["cuadra"] is True
    assert any("PRESENTADOS" in a for a in r["advertencias"])


def test_la_utilidad_2025_pasa_a_acumuladas_en_2026(apertura_real):
    lin = _lineas_esf(ef.situacion_financiera(date(2026, 3, 31), comparativo=False))
    assert lin["ganancias_acumuladas"]["valor"] == D("99172048.00")
    assert lin["ganancias_ejercicio"]["valor"] == D("0.00")


def test_er_2025_sale_del_presentado_y_avisa_la_diferencia_del_documento(apertura_real):
    r = ef.estado_resultados(date(2025, 1, 1), date(2025, 12, 31))
    assert r["fuentes"]["actual"] == "PRESENTADO"
    v = {fila["clave"]: fila["valor"] for fila in r["lineas"]}
    assert v["ingresos_ordinarios"] == D("267779000.70")
    assert v["utilidad_bruta"] == D("145778232.05")
    assert v["utilidad_neta"] == D("50165309.01")
    assert any("50165308.74" in a for a in r["advertencias"])


def test_er_2026_compara_contra_el_2025_presentado(apertura_real):
    _asiento(date(2026, 2, 1), [("111005", "1000", "0"), ("413501", "0", "1000")], "V26")
    r = ef.estado_resultados(date(2026, 1, 1), date(2026, 12, 31))
    assert r["fuentes"] == {"actual": "ERP", "comparativo": "PRESENTADO"}
    lin = {fila["clave"]: fila for fila in r["lineas"]}
    assert lin["ingresos_ordinarios"]["valor"] == D("1000.00")
    assert lin["ingresos_ordinarios"]["valor_anterior"] == D("267779000.70")


def test_flujo_2025_es_la_variacion_real_de_caja_y_cuadra(apertura_real):
    r = ef.flujo_efectivo(date(2025, 1, 1), date(2025, 12, 31))
    assert r["verificacion"]["cuadra"] is True
    resumen = r["resumen"]
    assert resumen["flujo_neto"]["valor"] == D("-27047029.11")
    assert (resumen["efectivo_inicial"]["valor"], resumen["efectivo_final"]["valor"]) == (
        D("40293551.11"),
        D("13246522.00"),
    )
    # Sin balance a 2023 (ni libro ni presentado) no se inventa un flujo 2024 que parte de 0.
    assert r["comparar_inicio"] is None
    assert any("Sin balance al inicio de 2024" in a for a in r["advertencias"])


def test_notas_2025_traen_el_detalle_presentado(apertura_real):
    n = ef.notas_estados_financieros(date(2025, 12, 31))
    assert n["fuentes"]["resultados"] == "PRESENTADO"
    notas = {x["numero"]: x for x in n["notas"]}
    assert sum(d["valor"] for d in notas[6]["detalle_presentado"]) == D("30617920.00")
    assert notas[6]["total"]["valor"] == D("30617920.00")  # concilia con el balance
    assert notas[14]["total"]["valor"] == D("55632134.00")
    assert sum(d["valor"] for d in notas[14]["detalle_presentado"]) == D("55632134.00")


def test_corte_intermedio_omite_el_comparativo_sin_datos(apertura_real):
    """Oct-2026 vs oct-2025: de 2025 solo hay cierre de ano (presentado), asi que no hay columna comparativa."""
    _asiento(date(2026, 2, 1), [("111005", "1000", "0"), ("413501", "0", "1000")], "V26B")
    esf = ef.situacion_financiera(date(2026, 10, 31))
    assert esf["corte_comparativo"] is None and esf["fuentes"]["comparativo"] is None
    assert any("Se omite la columna comparativa" in a for a in esf["advertencias"])
    er = ef.estado_resultados(date(2026, 1, 1), date(2026, 10, 31))
    assert er["comparar_inicio"] is None
    assert all(fila["valor_anterior"] is None for fila in er["lineas"])
    flujo = ef.flujo_efectivo(date(2026, 1, 1), date(2026, 10, 31))
    assert flujo["comparar_inicio"] is None and flujo["verificacion"]["cuadra"] is True
    notas = ef.notas_estados_financieros(date(2026, 10, 31))
    assert notas["corte_comparativo"] is None


def test_con_historia_propia_no_se_mezcla_lo_presentado():
    _asiento(date(2025, 3, 1), [("111005", "500", "0"), ("413501", "0", "500")], "H")
    r = ef.situacion_financiera(date(2025, 12, 31))
    assert r["fuentes"]["comparativo"] == "ERP"
    assert _lineas_esf(r)["efectivo"]["valor_anterior"] == D("0.00")
    er = ef.estado_resultados(date(2024, 1, 1), date(2024, 12, 31))
    assert er["fuentes"]["actual"] == "ERP"


def test_traslado_de_la_utilidad_anterior_no_cuenta_como_del_ejercicio():
    """2024 cierra con utilidad en 360505; en 2025 se traslada a 370505: el ejercicio 2025 no la incluye."""
    _asiento(date(2024, 12, 31), [("111005", "100", "0"), ("360505", "0", "100")], "U24")
    _asiento(date(2025, 4, 1), [("360505", "100", "0"), ("370505", "0", "100")], "T25")
    lin = _lineas_esf(ef.situacion_financiera(date(2025, 12, 31), comparativo=False))
    assert lin["ganancias_ejercicio"]["valor"] == D("0.00")
    assert lin["ganancias_acumuladas"]["valor"] == D("100.00")
