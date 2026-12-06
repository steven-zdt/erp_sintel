"""Liquidacion con el formato oficial: la hoja de referencia (Luis Molina, 17-02-2026) debe dar el mismo total."""

from datetime import date
from decimal import Decimal

import pytest

from apps.empleados.models import Contrato, Devengo, Empleado, LiquidacionPrestacion
from apps.empleados.services.liquidacion_formal import LiquidacionFormalService

LIQ = "/api/v1/empleados/liquidaciones-prestaciones/"

REFERENCIA = {
    "fecha_inicio": date(2025, 1, 1),
    "fecha_terminacion": "2026-02-17",
    "sueldo_basico": 1750905,
    "auxilio_transporte": 249095,
    "fecha_corte_prima": "2026-01-01",
    "fecha_corte_cesantias": "2025-01-01",
    "fecha_corte_vacaciones": "2025-01-01",
}


def test_hoja_de_referencia_da_los_mismos_valores():
    f = LiquidacionFormalService.calcular(**REFERENCIA)

    assert (f["tiempo_laborado_dias"], f["dias_prima"], f["dias_cesantias"]) == (407, 47, 407)
    assert f["total_base_liquidacion"] == Decimal("2000000.00")
    assert round(f["valor_vacaciones"]) == 989748
    assert round(f["valor_cesantias"]) == 2261111
    assert round(f["valor_intereses_cesantias"]) == 306757
    assert round(f["valor_prima"]) == 261111
    assert round(f["total_devengos"]) == 3818727
    assert f["total_deducciones"] == 0
    assert f["valor_en_letras"].startswith("Tres millones ochocientos dieciocho mil")


def test_vacaciones_tomadas_se_descuentan_y_ss_solo_sobre_salario():
    f = LiquidacionFormalService.calcular(
        **REFERENCIA,
        dias_vacaciones_tomadas=5,
        dias_salario_pendientes=10,
        horas_extras=50000,
        aplicar_deducciones_ss=True,
    )

    # 5 dias HABILES tomados = 120 dias de la formula (360 / 15 = 24 por dia): 407 - 120
    assert f["dias_vacaciones_pendientes"] == Decimal("287.00")
    # El auxilio de los 10 dias se paga pero NO es base de salud ni pension.
    base = Decimal(1750905) / 30 * 10 + Decimal("50000")
    assert f["base_deducciones"] == base
    assert f["deduccion_salud"] == (base * 4 / 100).quantize(Decimal("0.01"))
    assert f["valor_liquidacion"] == f["total_devengos"] - f["total_deducciones"]


def test_corte_posterior_a_la_terminacion_es_invalido():
    with pytest.raises(ValueError):
        LiquidacionFormalService.calcular(**{**REFERENCIA, "fecha_corte_prima": "2026-03-01"})


@pytest.mark.django_db
def test_crear_por_api_guarda_la_hoja_y_el_pdf_sale(api_admin, empresa):
    empleado = Empleado.objects.create(
        tipo_documento="CC",
        numero_documento="1013000001",
        primer_nombre="Luis",
        primer_apellido="Prueba",
        email="luis@example.com",
        eps="EPS001",
        afp="AFP001",
        arl="ARL001",
        fecha_ingreso="2025-01-01",
        estado="RETIRADO",
        fecha_retiro="2026-02-17",
    )
    contrato = Contrato.objects.create(
        empleado=empleado,
        tipo="OBRA",
        fecha_inicio="2025-01-01",
        salario_mensual=Decimal("1750905"),
        auxilio_transporte=Decimal("249095"),
        cargo="Tecnico instalaciones",
    )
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

    r = api_admin.post(
        LIQ,
        {
            "empleado_id": empleado.id,
            "contrato_id": contrato.id,
            "tipo_liquidacion": "LIQUIDACION_DEFINITIVA",
            "fecha_corte": "2026-02-17",
            "fecha_corte_prima": "2026-01-01",
            "fecha_corte_cesantias": "2025-01-01",
            "fecha_corte_vacaciones": "2025-01-01",
            "causa_liquidacion": "Terminacion contrato",
            "elaborado_por": "Contador de prueba",
        },
        format="json",
    )

    assert r.status_code == 201, r.content
    liq = LiquidacionPrestacion.objects.get(uuid=r.json()["uuid"])
    assert liq.dias_cesantias == 407 and liq.valor_total == Decimal("3818727.32")
    assert liq.causa_liquidacion == "Terminacion contrato"

    pdf = api_admin.get(f"{LIQ}{liq.uuid}/pdf/?formato=pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    html = api_admin.get(f"{LIQ}{liq.uuid}/pdf/")
    assert html.status_code == 200 and b"LA SUMA DE" in html.content
