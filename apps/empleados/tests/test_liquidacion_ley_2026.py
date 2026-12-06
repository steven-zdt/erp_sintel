"""Liquidacion (prima, cesantias, vacaciones y definitiva) con la plantilla como marco de referencia: todo
numero sale de sus parametros, con la ley de 2026 (SMMLV $1.750.905, Decreto 1470/2025)."""

from datetime import date
from decimal import Decimal

import pytest

from apps.empleados.models import Contrato, Devengo, Empleado, PlantillaLiquidacion
from apps.empleados.services.liquidacion_formal import LiquidacionFormalService, dias_360
from apps.empleados.services.plantilla_parametros import ESQUEMA, ParametrosNormativos

D = Decimal
LIQ = "/api/v1/empleados/liquidaciones-prestaciones/"


def _calcular(parametros=None, **kw):
    datos = dict(
        fecha_inicio=date(2026, 1, 1),
        fecha_terminacion=date(2026, 2, 28),
        sueldo_basico=D("1750905"),
        auxilio_transporte=D("249095"),
        parametros=ParametrosNormativos(parametros),
    )
    datos.update(kw)
    return LiquidacionFormalService.calcular(**datos)


def test_febrero_cuenta_como_mes_de_30_dias_segun_la_plantilla():
    assert _calcular()["dias_cesantias"] == 60  # 1-ene a 28-feb = 2 meses comerciales
    f = _calcular({"general": {"febrero_30": False}})
    assert f["dias_cesantias"] == 58
    assert dias_360(date(2026, 1, 1), date(2026, 2, 28)) == 58  # sin plantilla: conteo anterior
    assert dias_360(date(2028, 2, 1), date(2028, 2, 29), febrero_30=True) == 30  # bisiesto


def test_los_dias_de_vacaciones_tomados_son_habiles():
    inicio = dict(fecha_inicio=date(2025, 1, 1), fecha_terminacion=date(2025, 12, 30))
    f = _calcular(dias_vacaciones_tomadas=15, **inicio)
    assert f["dias_vacaciones"] == 360
    assert f["dias_vacaciones_pendientes"] == 0 and f["valor_vacaciones"] == 0
    # 10 de los 15 dias habiles de un ano: quedan 5 = 120 dias de la formula = 1/3 de 15 dias
    f = _calcular(dias_vacaciones_tomadas=10, **inicio)
    assert f["dias_vacaciones_pendientes"] == 120
    assert f["valor_vacaciones"] == (D("1750905") / 720 * 120).quantize(D("0.01"))
    # La plantilla puede mantener el criterio de restarlos tal cual.
    f = _calcular(
        {"vacaciones": {"tomados_en_habiles": False}}, dias_vacaciones_tomadas=15, **inicio
    )
    assert f["dias_vacaciones_pendientes"] == 345


def test_el_salario_pendiente_trae_su_auxilio_y_los_aportes_no_lo_incluyen():
    f = _calcular(dias_salario_pendientes=10, aplicar_deducciones_ss=True)
    assert f["salario_pendiente"] == D("666666.67")  # (1.750.905 + 249.095) / 30 x 10
    assert f["base_deducciones"] == D(
        "583635.00"
    )  # solo el sueldo: el auxilio no es base de aportes
    assert f["deduccion_salud"] == D("23345.40")
    f = _calcular({"general": {"auxilio_dias_pendientes": False}}, dias_salario_pendientes=10)
    assert f["salario_pendiente"] == D("583635.00")


def test_los_porcentajes_de_aportes_salen_de_la_plantilla():
    f = _calcular(
        {"pila": {"salud_empleado_pct": 5, "pension_empleado_pct": 3}},
        dias_salario_pendientes=30,
        aplicar_deducciones_ss=True,
    )
    assert (f["pct_salud"], f["pct_pension"]) == ("5", "3")
    assert f["deduccion_salud"] == D("87545.25") and f["deduccion_pension"] == D("52527.15")


def test_cada_parametro_nuevo_se_edita_en_la_plantilla():
    claves = {(s["seccion"], c["clave"]) for s in ESQUEMA for c in s["campos"]}
    assert {
        ("general", "febrero_30"),
        ("general", "auxilio_dias_pendientes"),
        ("vacaciones", "tomados_en_habiles"),
    } <= claves


@pytest.mark.django_db
def test_hay_una_plantilla_activa_con_la_ley_2026_por_cada_tipo_de_contrato():
    activas = {p.ambito: p for p in PlantillaLiquidacion.objects.filter(activa=True)}
    assert set(activas) == {"GENERAL", "INDEF", "FIJO", "OBRA", "PRESTACION"}
    for plantilla in activas.values():
        general = plantilla.parametros["general"]
        assert general["smlmv"] == 1750905 and general["febrero_30"] is True
        assert plantilla.vigente_desde == date(2026, 1, 1)


@pytest.fixture
def contrato_activo(db):
    empleado = Empleado.objects.create(
        tipo_documento="CC",
        numero_documento="1030405060",
        primer_nombre="Mario",
        primer_apellido="Ruiz",
        email="mario@example.com",
        eps="EPS001",
        afp="AFP001",
        arl="ARL001",
        fecha_ingreso="2025-01-01",
        estado="ACTIVO",
    )
    contrato = Contrato.objects.create(
        empleado=empleado,
        tipo="INDEF",
        fecha_inicio=date(2025, 1, 1),
        salario_mensual=D("2000000"),
        auxilio_transporte=D("0"),
        cargo="Tecnico",
    )
    Devengo.objects.create(
        empleado=empleado,
        contrato=contrato,
        periodo_mes="2026-01",
        fecha_pago="2026-01-30",
        salario_base=D("2000000"),
        salud_empleado=D("70000"),
        pension_empleado=D("70000"),
        neto_pagar=D("1860000"),
        estado_pago="PENDIENTE",
    )
    return contrato


@pytest.mark.django_db
def test_simular_sugiere_la_indemnizacion_de_la_plantilla_sin_sumarla(api_admin, contrato_activo):
    url = (
        f"{LIQ}simular/?contrato_uuid={contrato_activo.uuid}&fecha_corte=2026-06-30"
        "&tipo_liquidacion=LIQUIDACION_DEFINITIVA&sugerir_indemnizacion=SIN_JUSTA_CAUSA"
    )
    r = api_admin.get(url)
    assert r.status_code == 200, r.content
    cuerpo = r.json()
    sugerida = cuerpo["indemnizacion_sugerida"]
    # Indefinido bajo 10 SMMLV: 30 dias el primer ano + 20 por cada ano adicional (1,49 anos).
    assert sugerida["aplica"] is True and D(sugerida["valor"]) > D("2000000")
    assert D(cuerpo["hoja"]["indemnizacion"]) == 0  # se sugiere: quien liquida decide usarla
    assert cuerpo["plantilla"]["version"] >= 2
    assert cuerpo["porcentajes"] == {"salud_empleado": "4", "pension_empleado": "4"}


@pytest.mark.django_db
def test_sin_plantilla_activa_no_se_liquida(api_admin, contrato_activo):
    contrato_activo.plantilla = None
    contrato_activo.plantilla_snapshot = None
    contrato_activo.save(update_fields=["plantilla", "plantilla_snapshot"])
    PlantillaLiquidacion.objects.update(activa=False)
    r = api_admin.get(
        f"{LIQ}simular/?contrato_uuid={contrato_activo.uuid}&fecha_corte=2026-06-30"
        "&tipo_liquidacion=PRIMA_SERVICIOS"
    )
    assert r.status_code == 400 and "plantilla" in r.content.decode().lower()
