"""
Fase 13 de la auditoria (H13-4): repetir la integracion no duplica asientos en los casos que no tenian
prueba -- dos corridas que se cruzan, el pago de un periodo de nomina y las liquidaciones.
"""

from decimal import Decimal
from unittest.mock import patch

from django.utils import timezone

from apps.contabilidad.integracion.contabilizador import Contabilizador
from apps.contabilidad.integracion.extractores.nomina import ExtractorNomina
from apps.contabilidad.models import AsientoContable
from apps.contabilidad.services.business_service import ContabilidadBusinessService
from apps.contabilidad.tests.test_fase3_integracion_semilla import _sembrar_catalogos
from apps.empleados.models import Contrato, Devengo, Empleado, LiquidacionPrestacion, PeriodoNomina
from tests.base import SintelTestCase

D = Decimal


class IdempotenciaNominaTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        _sembrar_catalogos()
        self.hoy = timezone.localdate()
        self.empleado = Empleado.objects.create(
            tipo_documento="CC",
            numero_documento="1033300013",
            primer_nombre="Ana",
            primer_apellido="Fase13",
            email="ana.f13@example.com",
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

    def _devengo(self, **extra):
        return Devengo.objects.create(
            empleado=self.empleado,
            contrato=self.contrato,
            periodo_mes=self.hoy.strftime("%Y-%m"),
            fecha_pago=self.hoy,
            salario_base=D("1000000.00"),
            salud_empleado=D("40000.00"),
            pension_empleado=D("40000.00"),
            neto_pagar=D("920000.00"),
            estado_pago="APROBADO",
            **extra,
        )

    def _asientos(self, modelo, pk):
        return AsientoContable.objects.filter(
            documento_origen_app="empleados", documento_origen_modelo=modelo, documento_origen_id=pk
        )

    def test_dos_corridas_cruzadas_no_duplican_y_se_cuentan_como_omitidas(self):
        devengo = self._devengo()
        extractor = ExtractorNomina()
        pendientes = extractor.extraer_pendientes_contabilizables()
        self.assertEqual(extractor.contabilizar_pendientes()["contabilizados"], 1)

        # La segunda corrida ya habia leido sus pendientes y paso la comprobacion antes de que la
        # primera guardara: solo la restriccion unica de la base puede frenarla.
        with (
            patch.object(
                ExtractorNomina, "extraer_pendientes_contabilizables", return_value=pendientes
            ),
            patch.object(Contabilizador, "_validar_no_existe", return_value=None),
        ):
            resumen = ExtractorNomina().contabilizar_pendientes()

        self.assertEqual((resumen["omitidos"], resumen["errores"]), (1, []))
        self.assertEqual(self._asientos("Devengo", devengo.id).count(), 1)

    def test_el_pago_del_periodo_cancela_el_pasivo_una_sola_vez(self):
        periodo = PeriodoNomina.objects.create(
            periodo_mes=self.hoy.strftime("%Y-%m"),
            fecha_inicio=self.hoy.replace(day=1),
            fecha_fin=self.hoy,
            fecha_pago=self.hoy,
            estado="PAGADO",
            fecha_pago_real=self.hoy,
        )
        self._devengo(periodo=periodo)
        servicio = ContabilidadBusinessService()

        servicio.ejecutar_integracion_completa()
        servicio.ejecutar_integracion_completa()

        pago = self._asientos("PeriodoNomina", periodo.id).get()
        lineas = {
            (m.cuenta_codigo, m.debe, m.haber, m.tercero_nit or "") for m in pago.movimientos.all()
        }
        self.assertEqual(
            lineas,
            {
                ("250505", D("920000.00"), D("0"), "1033300013"),
                ("111005", D("0"), D("920000.00"), ""),
            },
        )

    def test_una_liquidacion_pagada_se_contabiliza_una_sola_vez(self):
        liquidacion = LiquidacionPrestacion.objects.create(
            empleado=self.empleado,
            contrato=self.contrato,
            tipo_liquidacion="PRIMA",
            fecha_corte=self.hoy,
            dias_base_calculo=180,
            base_salarial=D("2000000.00"),
            valor_prima=D("1000000.00"),
            valor_total=D("1000000.00"),
            estado="PAGADO",
        )
        servicio = ContabilidadBusinessService()

        primera = servicio.ejecutar_integracion_completa()
        segunda = servicio.ejecutar_integracion_completa()

        self.assertEqual(primera["extractores"]["ExtractorLiquidaciones"]["errores"], [])
        self.assertEqual(segunda["extractores"]["ExtractorLiquidaciones"]["total"], 0)
        asiento = self._asientos("LiquidacionPrestacion", liquidacion.id).get()
        self.assertEqual(
            sum(m.haber for m in asiento.movimientos.filter(cuenta_codigo="111005")),
            D("1000000.00"),
        )

    def _liquidacion(self, **extra):
        return LiquidacionPrestacion.objects.create(
            empleado=self.empleado,
            contrato=self.contrato,
            tipo_liquidacion="LIQUIDACION_DEFINITIVA",
            fecha_corte=self.hoy,
            dias_base_calculo=180,
            base_salarial=D("2000000.00"),
            valor_prima=D("600000.00"),
            valor_cesantias=D("400000.00"),
            estado="PAGADO",
            **extra,
        )

    def _lineas_liquidacion(self, liquidacion):
        ContabilidadBusinessService().ejecutar_integracion_completa()
        asiento = self._asientos("LiquidacionPrestacion", liquidacion.id).get()
        return {
            (m.cuenta_codigo, m.debe, m.haber, m.tercero_nit or "")
            for m in asiento.movimientos.filter(cuenta_codigo__in=("136595", "111005"))
        }

    def test_el_prestamo_descontado_se_abona_a_la_deuda_y_el_banco_paga_el_neto(self):
        liquidacion = self._liquidacion(
            otras_deducciones=D("300000.00"), valor_total=D("700000.00")
        )

        self.assertEqual(
            self._lineas_liquidacion(liquidacion),
            {
                ("136595", D("0"), D("300000.00"), "1033300013"),
                ("111005", D("0"), D("700000.00"), "1033300013"),
            },
        )

    def test_si_el_prestamo_supera_las_prestaciones_no_sale_dinero(self):
        liquidacion = self._liquidacion(
            otras_deducciones=D("1500000.00"), valor_total=D("-500000.00")
        )

        self.assertEqual(
            self._lineas_liquidacion(liquidacion),
            {("136595", D("0"), D("1000000.00"), "1033300013")},
        )

    def test_con_salario_pendiente_y_prestamo_queda_para_revision(self):
        liquidacion = self._liquidacion(
            salario_pendiente=D("100000.00"),
            otras_deducciones=D("100000.00"),
            valor_total=D("900000.00"),
        )

        ContabilidadBusinessService().ejecutar_integracion_completa()

        self.assertFalse(self._asientos("LiquidacionPrestacion", liquidacion.id).exists())
