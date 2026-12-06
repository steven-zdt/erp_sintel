"""Auditoria Empleados 2026-12-06: una nomina con horas extras debe contabilizarse cuadrada.

El neto a pagar suma `valor_horas_extras`; si el extractor no lo lleva como devengo, el asiento
(devengos = deducciones + neto) no cuadra y la nomina queda sin contabilizar."""

from decimal import Decimal

from django.utils import timezone

from apps.contabilidad.integracion.extractores.nomina import ExtractorNomina
from apps.contabilidad.models import AsientoContable, MovimientoContable
from apps.contabilidad.tests.test_fase3_integracion_semilla import _sembrar_catalogos
from apps.empleados.models import Contrato, Devengo, Empleado
from tests.base import SintelTestCase

D = Decimal


class NominaConHorasExtrasTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        _sembrar_catalogos()
        self.hoy = timezone.localdate()
        self.empleado = Empleado.objects.create(
            tipo_documento="CC",
            numero_documento="1010101010",
            primer_nombre="Ana",
            primer_apellido="Perez",
            email="ana.he@example.com",
            estado="ACTIVO",
            fecha_ingreso="2024-01-01",
            eps="EPS004",
            afp="AFP001",
            arl="ARL002",
        )
        self.contrato = Contrato.objects.create(
            empleado=self.empleado,
            tipo="INDEF",
            fecha_inicio="2024-01-01",
            salario_mensual=D("2000000.00"),
            cargo="Analista",
        )

    def test_las_horas_extras_entran_al_asiento_y_cuadra(self):
        devengo = Devengo.objects.create(
            empleado=self.empleado,
            contrato=self.contrato,
            periodo_mes=self.hoy.strftime("%Y-%m"),
            fecha_pago=self.hoy,
            salario_base=D("1000000.00"),
            valor_horas_extras=D("100000.00"),
            salud_empleado=D("40000.00"),
            pension_empleado=D("40000.00"),
            neto_pagar=D("1020000.00"),
            estado_pago="APROBADO",
        )
        resumen = ExtractorNomina().contabilizar_pendientes()
        self.assertEqual(resumen["errores"], [], resumen)
        asiento = AsientoContable.objects.get(
            documento_origen_modelo="Devengo", documento_origen_id=devengo.id
        )
        movs = MovimientoContable.objects.filter(asiento=asiento)
        self.assertEqual(sum(m.debe for m in movs), sum(m.haber for m in movs))
        self.assertEqual(sum(m.debe for m in movs), D("1100000.00"))
