"""Liquidaciones parciales por empleado (prima, cesantias, vacaciones) segun su contrato."""

from datetime import date
from decimal import Decimal

import pytest

from apps.empleados.models import Contrato, Devengo, Empleado, LiquidacionPrestacion
from apps.empleados.services.liquidacion_formal import LiquidacionFormalService

LIQ = "/api/v1/empleados/liquidaciones-prestaciones/"
BASE = {
    "fecha_inicio": date(2025, 1, 1),
    "sueldo_basico": 1750905,
    "auxilio_transporte": 249095,
}


def _empleado(documento, *, tipo_contrato="INDEF", con_nomina=True):
    empleado = Empleado.objects.create(
        tipo_documento="CC",
        numero_documento=documento,
        primer_nombre="Empleado",
        primer_apellido=documento,
        email=f"{documento}@example.com",
        eps="EPS001",
        afp="AFP001",
        arl="ARL001",
        fecha_ingreso="2025-01-01",
        estado="ACTIVO",
    )
    contrato = Contrato.objects.create(
        empleado=empleado,
        tipo=tipo_contrato,
        fecha_inicio="2025-01-01",
        salario_mensual=Decimal("1750905"),
        auxilio_transporte=Decimal("249095"),
        cargo="Tecnico",
    )
    if con_nomina:
        Devengo.objects.create(
            empleado=empleado,
            contrato=contrato,
            periodo_mes="2026-01",
            fecha_pago="2026-01-30",
            salario_base=Decimal("1750905"),
            salud_empleado=Decimal("70000"),
            pension_empleado=Decimal("70000"),
            neto_pagar=Decimal("1900000"),
            anulado=False,
        )
    return empleado, contrato


def test_prima_solo_liquida_su_concepto():
    f = LiquidacionFormalService.calcular(
        **BASE, fecha_terminacion="2026-06-30", tipo_liquidacion="PRIMA_SERVICIOS"
    )

    assert f["dias_prima"] == 180
    assert f["valor_prima"] == Decimal("1000000.00")  # 2.000.000 / 360 x 180
    assert (f["valor_cesantias"], f["valor_vacaciones"], f["valor_intereses_cesantias"]) == (
        0,
        0,
        0,
    )
    assert f["valor_liquidacion"] == f["valor_prima"]
    assert f["fecha_corte_cesantias"] is None and f["fecha_corte_vacaciones"] is None


def test_cesantias_incluyen_sus_intereses_y_vacaciones_van_desde_el_inicio():
    ces = LiquidacionFormalService.calcular(
        **BASE, fecha_terminacion="2025-12-31", tipo_liquidacion="CESANTIAS"
    )
    vac = LiquidacionFormalService.calcular(
        **BASE, fecha_terminacion="2025-12-31", tipo_liquidacion="VACACIONES"
    )

    assert ces["valor_cesantias"] == Decimal("2000000.00")
    assert ces["valor_intereses_cesantias"] == Decimal("240000.00")
    assert ces["valor_liquidacion"] == Decimal("2240000.00")
    assert vac["dias_vacaciones"] == 360 and vac["valor_vacaciones"] == Decimal("875452.50")
    assert vac["valor_prima"] == 0 and vac["valor_cesantias"] == 0


def test_parcial_no_cobra_salario_pendiente_ni_indemnizacion():
    f = LiquidacionFormalService.calcular(
        **BASE,
        fecha_terminacion="2026-06-30",
        tipo_liquidacion="PRIMA_SERVICIOS",
        dias_salario_pendientes=10,
        indemnizacion=500000,
        aplicar_deducciones_ss=True,
    )

    assert f["salario_pendiente"] == 0 and f["indemnizacion"] == 0 and f["deduccion_salud"] == 0


def test_no_vuelve_a_pagar_lo_ya_liquidado():
    previos = {"prima": date(2026, 6, 30)}

    nueva = LiquidacionFormalService.calcular(
        **BASE,
        fecha_terminacion="2026-12-31",
        tipo_liquidacion="PRIMA_SERVICIOS",
        cortes_previos=previos,
    )
    assert nueva["fecha_corte_prima"] == date(2026, 7, 1) and nueva["dias_prima"] == 180

    with pytest.raises(ValueError, match="ya se liquidó hasta el 30-06-2026"):
        LiquidacionFormalService.calcular(
            **BASE,
            fecha_terminacion="2026-06-30",
            tipo_liquidacion="PRIMA_SERVICIOS",
            cortes_previos=previos,
        )


@pytest.mark.django_db
def test_crear_por_api_dos_veces_rechaza_el_periodo_repetido(api_admin, empresa):
    empleado, contrato = _empleado("1013100001")
    datos = {
        "empleado_id": empleado.id,
        "contrato_id": contrato.id,
        "tipo_liquidacion": "PRIMA_SERVICIOS",
        "fecha_corte": "2026-06-30",
    }

    primera = api_admin.post(LIQ, datos, format="json")
    repetida = api_admin.post(LIQ, datos, format="json")

    assert primera.status_code == 201, primera.content
    assert Decimal(primera.json()["valor_total"]) == Decimal("1000000.00")
    assert repetida.status_code in (400, 422)
    assert "ya se liquidó" in repetida.content.decode()
    assert LiquidacionPrestacion.objects.filter(contrato=contrato).count() == 1


@pytest.mark.django_db
def test_contrato_de_prestacion_no_causa_prestaciones(api_admin, empresa):
    empleado, contrato = _empleado("1013100002", tipo_contrato="PRESTACION")

    r = api_admin.post(
        LIQ,
        {
            "empleado_id": empleado.id,
            "contrato_id": contrato.id,
            "tipo_liquidacion": "VACACIONES",
            "fecha_corte": "2026-06-30",
        },
        format="json",
    )

    assert r.status_code in (400, 422)
    assert "prestación de servicios" in r.content.decode()
    assert not LiquidacionPrestacion.objects.filter(contrato=contrato).exists()


@pytest.mark.django_db
def test_lote_simula_aplica_y_omite_a_quien_no_se_puede(api_admin, empresa):
    _empleado("1013100003")
    _empleado("1013100004")
    _empleado("1013100005", tipo_contrato="PRESTACION")
    _empleado("1013100006", con_nomina=False)
    cuerpo = {"tipo_liquidacion": "PRIMA_SERVICIOS", "fecha_corte": "2026-06-30"}

    simulada = api_admin.post(f"{LIQ}generar-lote/", cuerpo, format="json")
    assert simulada.status_code == 200, simulada.content
    assert (simulada.json()["liquidadas"], simulada.json()["omitidas"]) == (2, 2)
    assert not LiquidacionPrestacion.objects.exists()  # simular no escribe

    aplicada = api_admin.post(f"{LIQ}generar-lote/", {**cuerpo, "aplicar": True}, format="json")
    assert aplicada.status_code == 201, aplicada.content
    assert Decimal(aplicada.json()["total"]) == Decimal("2000000.00")
    assert LiquidacionPrestacion.objects.count() == 2

    otra_vez = api_admin.post(f"{LIQ}generar-lote/", {**cuerpo, "aplicar": True}, format="json")
    assert otra_vez.json()["liquidadas"] == 0
    assert LiquidacionPrestacion.objects.count() == 2


@pytest.mark.django_db
def test_pdf_parcial_muestra_solo_su_concepto(api_admin, empresa):
    empleado, contrato = _empleado("1013100007")
    r = api_admin.post(
        LIQ,
        {
            "empleado_id": empleado.id,
            "contrato_id": contrato.id,
            "tipo_liquidacion": "CESANTIAS",
            "fecha_corte": "2025-12-31",
        },
        format="json",
    )
    uuid = r.json()["uuid"]

    pdf = api_admin.get(f"{LIQ}{uuid}/pdf/?formato=pdf")
    html = api_admin.get(f"{LIQ}{uuid}/pdf/").content.decode()

    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert "Liquidación de cesantías e intereses" in html
    assert "Intereses de cesantías" in html and "Prima de servicios" not in html
    assert "Resumen descuentos" not in html
