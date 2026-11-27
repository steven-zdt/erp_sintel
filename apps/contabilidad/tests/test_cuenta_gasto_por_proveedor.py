"""
Cuenta de gasto predeterminada del Proveedor: la compra va a la cuenta del tercero, no a la generica.

La ReglaContable resuelve por (tipo de documento, concepto) y no tiene dimension de tercero, asi que toda
compra caia en la cuenta de la plantilla (519595 "Otros Gastos Diversos") y habia que reclasificarla a mano
(hallazgo H-17 del plan de estados financieros). Con la cuenta configurada en el maestro de proveedores, el
extractor la pasa como `cuenta_hint` y el resolver la respeta por encima de la plantilla y de la regla.
"""

from decimal import Decimal
from io import StringIO

from django.core.management import call_command
from django.utils import timezone

from apps.contabilidad.integracion.extractores.facturas import ExtractorFacturas
from apps.contabilidad.models import MovimientoContable
from apps.facturas.models import Factura, NotaCredito
from apps.proveedores.models import Proveedor
from tests.base import SintelTestCase

D = Decimal
CUENTA_GENERICA = "519595"  # la de la plantilla de COMPRA
CUENTA_PROVEEDOR = "519530"  # "Utiles, Papeleria y Fotocopias": auxiliar real de la semilla
OTRA_CUENTA = "513535"  # "Telefono / Internet"


class CuentaGastoPorProveedorTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        hoy = timezone.localdate()
        for comando, kwargs in (
            ("seed_cuentas_puc_pymes", {}),
            ("seed_tipos_comprobante", {}),
            ("seed_reglas_contables", {}),
            ("seed_periodos_contables", {"year": str(hoy.year)}),
        ):
            call_command(comando, stdout=StringIO(), stderr=StringIO(), **kwargs)
        self.ahora = timezone.now()
        self.n = 0

    # --- utilidades -------------------------------------------------------------------------------
    def _proveedor(self, nit, cuenta=""):
        return Proveedor.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento=nit,
            razon_social=f"Proveedor {nit}",
            cuenta_gasto_predeterminada=cuenta,
        )

    def _compra(self, nit):
        self.n += 1
        return Factura.objects.create(
            numero=f"CGP{self.n}",
            prefijo="CGP",
            consecutivo=self.n,
            tipo="FE",
            estado="ACEPTADA",
            naturaleza="COMPRA",
            fecha_emision=self.ahora,
            emisor_nit=nit,
            emisor_razon_social=f"Proveedor {nit}",
            receptor_nit="800555001",
            receptor_razon_social="SINTEL",
            subtotal=D("1000000.00"),
            impuestos=D("190000.00"),
            total=D("1190000.00"),
        )

    def _hint(self, factura):
        dto = next(
            d
            for d in ExtractorFacturas().extraer_pendientes()
            if d.documento_origen.modelo == "Factura" and d.documento_origen.id == factura.id
        )
        return next(ln for ln in dto.lineas if ln.concepto == "GASTO_GENERAL").cuenta_hint

    # --- extraccion -------------------------------------------------------------------------------
    def test_la_compra_de_un_proveedor_con_cuenta_lleva_esa_cuenta_como_hint(self):
        self._proveedor("900700001", CUENTA_PROVEEDOR)
        self.assertEqual(self._hint(self._compra("900700001")), CUENTA_PROVEEDOR)

    def test_sin_cuenta_configurada_no_hay_hint_y_manda_la_plantilla(self):
        self._proveedor("900700002")
        self.assertIsNone(self._hint(self._compra("900700002")))

    def test_un_proveedor_que_no_existe_en_el_maestro_no_rompe_la_extraccion(self):
        self.assertIsNone(self._hint(self._compra("900700003")))

    def test_cada_factura_recibe_la_cuenta_de_SU_proveedor(self):
        self._proveedor("900700004", CUENTA_PROVEEDOR)
        self._proveedor("900700005", OTRA_CUENTA)
        self._proveedor("900700006")
        con_cuenta = self._compra("900700004")
        otra_cuenta = self._compra("900700005")
        sin_cuenta = self._compra("900700006")
        self.assertEqual(self._hint(con_cuenta), CUENTA_PROVEEDOR)
        self.assertEqual(self._hint(otra_cuenta), OTRA_CUENTA)
        self.assertIsNone(self._hint(sin_cuenta))

    # --- contabilizacion (extremo a extremo) ------------------------------------------------------
    def test_el_asiento_de_la_compra_debita_la_cuenta_del_proveedor(self):
        self._proveedor("900700007", CUENTA_PROVEEDOR)
        factura = self._compra("900700007")
        ExtractorFacturas().contabilizar_pendientes()
        cuentas = set(
            MovimientoContable.objects.filter(
                asiento__documento_origen_modelo="Factura",
                asiento__documento_origen_id=factura.id,
                debe__gt=0,
            ).values_list("cuenta_codigo", flat=True)
        )
        self.assertIn(CUENTA_PROVEEDOR, cuentas)
        self.assertNotIn(CUENTA_GENERICA, cuentas)

    def test_sin_cuenta_del_proveedor_el_asiento_sigue_usando_la_generica(self):
        self._proveedor("900700008")
        factura = self._compra("900700008")
        ExtractorFacturas().contabilizar_pendientes()
        cuentas = set(
            MovimientoContable.objects.filter(
                asiento__documento_origen_modelo="Factura",
                asiento__documento_origen_id=factura.id,
                debe__gt=0,
            ).values_list("cuenta_codigo", flat=True)
        )
        self.assertIn(CUENTA_GENERICA, cuentas)

    def test_la_nota_credito_devuelve_el_gasto_a_la_misma_cuenta(self):
        self._proveedor("900700009", CUENTA_PROVEEDOR)
        factura = self._compra("900700009")
        nota = NotaCredito.objects.create(
            factura=factura,
            numero="NC-CGP1",
            fecha_emision=self.ahora,
            subtotal=D("100000.00"),
            impuestos=D("19000.00"),
            total=D("119000.00"),
        )
        dto = next(
            d
            for d in ExtractorFacturas().extraer_pendientes()
            if d.documento_origen.modelo == "NotaCredito" and d.documento_origen.id == nota.id
        )
        linea = next(ln for ln in dto.lineas if ln.concepto == "DEVOLUCION_COMPRA")
        self.assertEqual(linea.cuenta_hint, CUENTA_PROVEEDOR)
