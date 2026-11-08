"""G5-02: "Con nomina pagada" cuenta colaboradores distintos con devengo PAGADO; sin pagos en el mes
en curso muestra el ultimo mes pagado, y avisa si falta el periodo en curso."""

from datetime import date
from decimal import Decimal
from unittest.mock import patch

import pytest

from apps.empleados.models import Contrato, Devengo, Empleado, PeriodoNomina
from apps.empleados.services.selectors import NominaSummarySelector

pytestmark = pytest.mark.django_db


def _empleado(doc, nombre):
    e = Empleado.objects.create(
        tipo_documento="CC",
        numero_documento=doc,
        primer_nombre=nombre,
        primer_apellido="Prueba",
        email=f"{doc}@example.com",
        estado="ACTIVO",
        fecha_ingreso="2024-01-01",
        eps="EPS004",
        afp="AFP001",
        arl="ARL002",
    )
    c = Contrato.objects.create(
        empleado=e,
        tipo="INDEF",
        fecha_inicio="2024-01-01",
        salario_mensual=Decimal("1000000.00"),
        cargo="Operario",
    )
    return e, c


def _devengo(e, c, mes, dia, estado_pago, neto="800000.00"):
    return Devengo.objects.create(
        empleado=e,
        contrato=c,
        periodo_mes=mes,
        fecha_pago=f"{mes}-{dia}",
        salario_base=Decimal(neto),
        salud_empleado=Decimal("0.00"),
        pension_empleado=Decimal("0.00"),
        neto_pagar=Decimal(neto),
        estado_pago=estado_pago,
    )


def _resumen(hoy):
    with patch("apps.empleados.services.selectors.fecha_referencia", return_value=hoy):
        return NominaSummarySelector.get_summary()


def test_cuenta_colaboradores_distintos_con_devengo_pagado():
    a, ca = _empleado("1001", "Ana")
    b, cb = _empleado("1002", "Beto")
    _devengo(a, ca, "2026-10", "15", "PAGADO")
    _devengo(a, ca, "2026-10", "30", "PAGADO")  # segunda quincena: sigue siendo 1 colaborador
    _devengo(b, cb, "2026-10", "15", "PENDIENTE")  # sin pagar: no cuenta

    r = _resumen(date(2026, 10, 31))

    assert r["empleados_pagados"] == 1
    assert r["total_nomina_mes"] == "1600000.00"
    assert r["mes_referencia"] == "2026-10" and not r["mes_referencia_es_ultimo_pagado"]


def test_sin_pagos_en_el_mes_en_curso_muestra_el_ultimo_mes_pagado():
    a, ca = _empleado("1003", "Ana")
    _devengo(a, ca, "2026-10", "15", "PAGADO")

    r = _resumen(date(2026, 11, 7))

    assert (r["empleados_pagados"], r["total_nomina_mes"]) == (1, "800000.00")
    assert r["mes_referencia"] == "2026-10" and r["mes_referencia_es_ultimo_pagado"]


def test_avisa_si_falta_el_periodo_en_curso():
    PeriodoNomina.objects.create(
        periodo_mes="2026-10",
        fecha_inicio="2026-10-01",
        fecha_fin="2026-10-15",
        fecha_pago="2026-10-15",
    )

    atrasada = _resumen(date(2026, 11, 7))
    al_dia = _resumen(date(2026, 10, 10))

    assert atrasada["nomina_atrasada"] and "15/10/2026" in atrasada["nomina_atrasada_detalle"]
    assert not al_dia["nomina_atrasada"]
