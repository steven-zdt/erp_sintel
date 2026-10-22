"""Lote 5, E-02: una nomina ya PAGADA no se anula (el dinero salio)."""

from decimal import Decimal

import pytest
from rest_framework.exceptions import ValidationError

from apps.empleados.models import Contrato, Devengo, Empleado
from apps.empleados.services.business_service import DevengoBusinessService


def _devengo(estado_pago):
    empleado = Empleado.objects.create(
        tipo_documento="CC",
        numero_documento="1010101010",
        primer_nombre="Ana",
        primer_apellido="Perez",
        email="ana@l5.test",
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
        salario_mensual=Decimal("2000000.00"),
        cargo="Dev",
    )
    return Devengo.objects.create(
        empleado=empleado,
        contrato=contrato,
        periodo_mes="2026-01",
        fecha_pago="2026-01-20",
        salario_base=Decimal("2000000.00"),
        salud_empleado=Decimal("80000.00"),
        pension_empleado=Decimal("80000.00"),
        neto_pagar=Decimal("1980000.00"),
        estado_pago=estado_pago,
    )


@pytest.mark.django_db
def test_nomina_pagada_no_se_anula():
    devengo = _devengo("PAGADO")
    with pytest.raises(ValidationError):
        DevengoBusinessService.anular_devengo(devengo)
    devengo.refresh_from_db()
    assert devengo.anulado is False


@pytest.mark.django_db
def test_nomina_aprobada_si_se_anula():
    devengo = _devengo("APROBADO")
    DevengoBusinessService.anular_devengo(devengo)
    devengo.refresh_from_db()
    assert devengo.anulado is True
