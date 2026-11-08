"""G5-01: no se retira con fecha anterior a nominas ya pagables; el resumen del periodo avisa."""

from datetime import date
from decimal import Decimal

import pytest
from rest_framework.exceptions import ValidationError

from apps.empleados.models import Contrato, Devengo, Empleado, PeriodoNomina
from apps.empleados.services.business_service import EmpleadoBusinessService
from apps.empleados.services.selectors import PeriodoNominaSelector

pytestmark = pytest.mark.django_db


@pytest.fixture
def nomina(db):
    empleado = Empleado.objects.create(
        tipo_documento="CC",
        numero_documento="1077000111",
        primer_nombre="Pedro",
        primer_apellido="Pagado",
        email="pedro.pag@example.com",
        estado="ACTIVO",
        fecha_ingreso="2024-01-01",
        eps="EPS004",
        afp="AFP001",
        arl="ARL002",
    )
    contrato = Contrato.objects.create(
        empleado=empleado,
        tipo="INDEF",
        fecha_inicio="2024-01-01",
        salario_mensual=Decimal("1500000.00"),
        cargo="Operario",
    )
    periodo = PeriodoNomina.objects.create(
        periodo_mes="2026-08",
        fecha_inicio="2026-08-01",
        fecha_fin="2026-08-31",
        fecha_pago="2026-08-15",
    )
    devengo = Devengo.objects.create(
        empleado=empleado,
        contrato=contrato,
        periodo=periodo,
        periodo_mes="2026-08",
        fecha_pago="2026-08-15",
        salario_base=Decimal("1500000.00"),
        salud_empleado=Decimal("0.00"),
        pension_empleado=Decimal("0.00"),
        neto_pagar=Decimal("1500000.00"),
    )
    empleado.refresh_from_db()
    return empleado, periodo, devengo


def test_no_se_retira_con_fecha_anterior_a_nominas_con_pago_posterior(nomina):
    empleado, _periodo, _devengo = nomina

    with pytest.raises(ValidationError) as exc:
        EmpleadoBusinessService.retirar_empleado(
            empleado, motivo_retiro="RENUNCIA", fecha_retiro=date(2026, 7, 1)
        )

    assert "2026-08" in str(exc.value)
    empleado.refresh_from_db()
    assert empleado.estado == "ACTIVO"


def test_el_resumen_del_periodo_avisa_de_pagos_posteriores_al_retiro(nomina):
    empleado, periodo, _devengo = nomina
    Empleado.objects.filter(pk=empleado.pk).update(estado="RETIRADO", fecha_retiro="2026-07-01")

    resumen = PeriodoNominaSelector.get_resumen(periodo.id)

    assert resumen["retirados_con_pago"] == 1
    assert "Pedro Pagado" in resumen["retirados_con_pago_detalle"][0]
