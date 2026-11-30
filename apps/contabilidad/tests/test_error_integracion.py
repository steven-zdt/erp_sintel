"""
H13-3 de la auditoria: el motivo por el que un documento no se contabiliza queda en la base, se ve en el
informe del periodo y en la validacion del cierre, y se borra solo cuando el documento deja de fallar.
"""

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.utils import timezone

from apps.contabilidad.integracion.contabilizador import Contabilizador
from apps.contabilidad.integracion.excepciones import ReglaContableNoDefinidaError
from apps.contabilidad.integracion.extractores.pagos_nomina import ExtractorLiquidaciones
from apps.contabilidad.models import AsientoContable, ErrorIntegracion
from apps.contabilidad.services.business_service import ContabilidadBusinessService
from apps.contabilidad.tests.test_fase3_integracion_semilla import _sembrar_catalogos
from apps.empleados.models import Contrato, Empleado, LiquidacionPrestacion
from tests.base import SintelTestCase

D = Decimal
SIN_REGLA = ReglaContableNoDefinidaError("No hay regla para PAGO_LIQUIDACION.")


class ErrorIntegracionTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        _sembrar_catalogos()
        self.hoy = timezone.localdate()
        self.empleado = Empleado.objects.create(
            tipo_documento="CC",
            numero_documento="1033300133",
            primer_nombre="Ana",
            primer_apellido="Motivo",
            email="ana.h133@example.com",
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

    def _prima(self):
        return LiquidacionPrestacion.objects.create(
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

    def _bloqueo(self):
        rango = SimpleNamespace(
            fecha_inicio=self.hoy, fecha_fin=self.hoy, periodo=self.hoy.strftime("%Y-%m")
        )
        return next(
            b
            for b in ContabilidadBusinessService.documentos_sin_contabilizar(rango)
            if b["app"] == "liquidaciones"
        )

    def test_el_motivo_queda_guardado_se_ve_y_se_borra_al_contabilizar(self):
        liquidacion = self._prima()
        self.assertNotIn("Último intento", self._bloqueo()["detalle"])

        with patch.object(Contabilizador, "contabilizar", side_effect=SIN_REGLA):
            ExtractorLiquidaciones().contabilizar_pendientes()
            ExtractorLiquidaciones().contabilizar_pendientes()  # repetir no duplica la fila

        error = ErrorIntegracion.objects.get()
        self.assertEqual(
            (error.extractor, error.documento_origen_id, error.motivo),
            ("ExtractorLiquidaciones", liquidacion.id, str(SIN_REGLA)),
        )
        bloqueo = self._bloqueo()
        self.assertIn(f"Último intento: {error.numero}: No hay regla", bloqueo["detalle"])
        self.assertEqual(len(bloqueo["motivos"]), 1)

        self.assertEqual(ExtractorLiquidaciones().contabilizar_pendientes()["contabilizados"], 1)
        self.assertFalse(ErrorIntegracion.objects.exists())
        self.assertEqual(AsientoContable.objects.count(), 1)

    def test_el_documento_eliminado_no_deja_su_motivo(self):
        liquidacion = self._prima()
        with patch.object(Contabilizador, "contabilizar", side_effect=SIN_REGLA):
            ExtractorLiquidaciones().contabilizar_pendientes()
        liquidacion.delete()

        ExtractorLiquidaciones().contabilizar_pendientes()

        self.assertFalse(ErrorIntegracion.objects.exists())

    def test_la_simulacion_no_guarda_motivos(self):
        self._prima()
        with patch.object(Contabilizador, "contabilizar", side_effect=SIN_REGLA):
            self.assertEqual(len(ExtractorLiquidaciones().simular_pendientes()["errores"]), 1)
        self.assertFalse(ErrorIntegracion.objects.exists())
