"""Carga historica de nomina ya pagada: `procesar_devengo(historico=True)` no usa la resolucion DIAN."""

from datetime import date
from decimal import Decimal

import pytest

from apps.empleados.models import Contrato, Devengo, Empleado, ResolucionDIAN, TransmisionNominaDIAN
from apps.empleados.services.business_service import DevengoBusinessService

pytestmark = pytest.mark.django_db


@pytest.fixture
def empleado_y_contrato():
    empleado = Empleado.objects.create(
        tipo_documento="CC",
        numero_documento="9001000111",
        primer_nombre="Historico",
        primer_apellido="Prueba",
        email="historico@sintel.local",
        fecha_ingreso=date(2025, 1, 1),
        eps="EPS001",
        afp="AFP001",
        arl="ARL001",
        nivel_riesgo_arl="I",
    )
    contrato = Contrato.objects.create(
        empleado=empleado,
        tipo="INDEF",
        fecha_inicio=date(2026, 1, 1),
        salario_mensual=Decimal("1750000"),
        cargo="Prueba",
        estado="ACTIVO",
    )
    return empleado, contrato


def _datos(contrato):
    return {
        "contrato": contrato,
        "periodo_mes": "2026-01",
        "fecha_inicio": date(2026, 1, 1),
        "fecha_fin": date(2026, 1, 15),
        "fecha_pago": date(2026, 1, 15),
        "dias_laborados": Decimal("15"),
        "otros_devengos": Decimal("175000"),
        "prestamos": Decimal("200000"),
        "descuentos_operativos": Decimal("12000"),
    }


def test_sin_resolucion_vigente_el_flujo_normal_rechaza(empleado_y_contrato):
    empleado, contrato = empleado_y_contrato
    with pytest.raises(Exception, match="resolucion"):
        DevengoBusinessService.procesar_devengo(empleado, contrato, _datos(contrato))


def test_historico_calcula_igual_y_no_toca_la_resolucion(empleado_y_contrato):
    empleado, contrato = empleado_y_contrato
    resolucion = ResolucionDIAN.objects.create(
        numero_resolucion="HIST-1",
        prefijo="SETT",
        rango_desde=1,
        rango_hasta=100,
        fecha_resolucion=date(2026, 10, 1),
        fecha_inicio=date(2026, 10, 28),
        fecha_fin=date(2026, 12, 31),
        vigente=True,
    )
    consecutivo = resolucion.consecutivo
    devengo = DevengoBusinessService.procesar_devengo(
        empleado, contrato, _datos(contrato), historico=True
    )
    # 875.000 de salario + 175.000 de rodamiento - salud y pension - 200.000 prestamo - 12.000 celular.
    # El salario pactado (1.750.000) queda bajo el SMMLV 2026 (1.750.905): el IBC es el minimo,
    # 875.452,50 por 15 dias, y el 4 % de cada aporte da 35.018,10.
    assert devengo.salario_base == Decimal("875000.00")
    assert devengo.salud_empleado == Decimal("35018.10") == devengo.pension_empleado
    assert devengo.neto_pagar == Decimal("767963.80")
    assert not TransmisionNominaDIAN.objects.filter(devengo=devengo).exists()
    resolucion.refresh_from_db()
    assert resolucion.consecutivo == consecutivo
    assert Devengo.objects.count() == 1
