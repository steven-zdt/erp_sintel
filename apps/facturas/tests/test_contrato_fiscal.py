"""
Fase 1 de PLAN_ACCION_AUDITORIA_FACTURAS.md: contrato fiscal normalizado
(FacturaInterAppAPI.contrato_fiscal). No inventa ningun dato que el sistema no calcule hoy --
estos tests verifican que los campos NO disponibles (descuentos, cargos, componentes A/I/U por
separado) salen explicitamente en None + listados en "no_disponible", nunca como 0 ni omitidos
en silencio.
"""

from decimal import Decimal

from apps.facturas.models import Factura, FacturaAnexos, FacturaImpuesto, ItemFactura, NotaCredito
from apps.facturas.services.business_service import FacturaInterAppAPI
from tests.base import SintelTestCase


class ContratoFiscalFacturaNormalTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        self.factura = Factura.objects.create(
            numero="FCN-TEST-1",
            tipo=Factura.TipoFactura.FE,
            naturaleza=Factura.Naturaleza.VENTA,
            estado=Factura.Estado.ACEPTADA,
            fecha_emision="2026-06-01T10:00:00Z",
            emisor_nit=self.empresa.nit,
            emisor_razon_social=self.empresa.razon_social,
            receptor_nit="900111222",
            receptor_razon_social="Cliente Contrato Fiscal SAS",
            moneda="COP",
            subtotal=Decimal("100000.00"),
            impuestos=Decimal("19000.00"),
            total=Decimal("119000.00"),
            cufe="fake-cufe-contrato-normal",
        )
        ItemFactura.objects.create(
            factura=self.factura,
            descripcion="Servicio de prueba",
            cantidad=Decimal("1.00"),
            valor_unitario=Decimal("100000.00"),
            porcentaje_iva=Decimal("19.00"),
            valor_iva=Decimal("19000.00"),
            subtotal=Decimal("100000.00"),
            total=Decimal("119000.00"),
        )
        FacturaImpuesto.objects.create(
            factura=self.factura,
            tipo_impuesto=FacturaImpuesto.TipoImpuesto.IVA,
            porcentaje=Decimal("19.00"),
            base_imponible=Decimal("100000.00"),
            valor_impuesto=Decimal("19000.00"),
        )
        self.factura.refresh_from_db()

    def test_clasifica_iva_normal(self):
        contrato = FacturaInterAppAPI.contrato_fiscal(self.factura)
        self.assertEqual(contrato["clasificacion_fiscal"], "IVA_NORMAL")
        self.assertIsNone(contrato["aiu"])
        self.assertEqual(contrato["totales"]["subtotal"], Decimal("100000.00"))
        self.assertEqual(contrato["totales"]["iva_normal"], Decimal("19000.00"))
        self.assertIsNone(contrato["totales"]["iva_aiu"])
        self.assertEqual(contrato["totales"]["base_gravable"], Decimal("100000.00"))
        self.assertEqual(contrato["totales"]["total_documento"], Decimal("119000.00"))

    def test_descuentos_y_cargos_no_disponibles_explicitos(self):
        contrato = FacturaInterAppAPI.contrato_fiscal(self.factura)
        self.assertIsNone(contrato["totales"]["descuentos"])
        self.assertIsNone(contrato["totales"]["cargos"])
        self.assertEqual(len(contrato["no_disponible"]), 2)
        self.assertTrue(any("descuentos" in msg for msg in contrato["no_disponible"]))
        self.assertTrue(any("cargos" in msg for msg in contrato["no_disponible"]))

    def test_sin_nota_credito_ni_xml_anexo(self):
        contrato = FacturaInterAppAPI.contrato_fiscal(self.factura)
        self.assertIsNone(contrato["nota_credito_uuid"])
        self.assertFalse(contrato["trazabilidad"]["xml_original_disponible"])
        self.assertIsNone(contrato["trazabilidad"]["estado_validacion"])

    def test_con_xml_anexo_y_nota_credito_vinculados(self):
        FacturaAnexos.objects.create(factura=self.factura, ubl_xml="<Invoice>...</Invoice>")
        nc = NotaCredito.objects.create(
            factura=self.factura,
            numero="NC-TEST-1",
            cude="fake-cude-contrato-1",
            fecha_emision="2026-06-05T10:00:00Z",
            subtotal=Decimal("10000.00"),
            impuestos=Decimal("1900.00"),
            total=Decimal("11900.00"),
            ref_factura_numero=self.factura.numero,
            ref_factura_cufe=self.factura.cufe,
        )
        self.factura.refresh_from_db()
        contrato = FacturaInterAppAPI.contrato_fiscal(self.factura)
        self.assertEqual(contrato["nota_credito_uuid"], str(nc.uuid))
        self.assertTrue(contrato["trazabilidad"]["xml_original_disponible"])


class ContratoFiscalFacturaAiuTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        # Valores reales de FST355 (ver apps/ventas/tests/test_venta_factura_aiu.py).
        self.factura = Factura.objects.create(
            numero="FST-AIU-TEST",
            tipo=Factura.TipoFactura.FE,
            naturaleza=Factura.Naturaleza.VENTA,
            estado=Factura.Estado.ACEPTADA,
            fecha_emision="2026-01-21T10:18:00Z",
            emisor_nit=self.empresa.nit,
            emisor_razon_social=self.empresa.razon_social,
            receptor_nit="901761387",
            receptor_razon_social="Cliente AIU SAS",
            moneda="COP",
            subtotal=Decimal("3819484.00"),
            impuestos=Decimal("36285.10"),
            total=Decimal("3855769.10"),
            cufe="fake-cufe-contrato-aiu",
            # Desde 2026-11-18 la modalidad se guarda con la evidencia del XML (nota AIU + base
            # gravable): aqui la factura ya viene clasificada AIU, como FST355 real.
            modalidad_iva=Factura.ModalidadIva.AIU,
        )
        ItemFactura.objects.create(
            factura=self.factura,
            descripcion="Mano de obra, instalaciones electricas y obra civil",
            cantidad=Decimal("1.00"),
            valor_unitario=Decimal("3819484.00"),
            porcentaje_iva=Decimal("19.00"),
            valor_iva=Decimal("36285.10"),
            subtotal=Decimal("3819484.00"),
            total=Decimal("3855769.10"),
        )
        self.factura.refresh_from_db()

    def test_clasifica_iva_aiu_y_expone_base_gravable(self):
        contrato = FacturaInterAppAPI.contrato_fiscal(self.factura)
        self.assertEqual(contrato["clasificacion_fiscal"], "IVA_AIU")
        self.assertIsNotNone(contrato["aiu"])
        self.assertEqual(contrato["aiu"]["base_gravable"], Decimal("190974.21"))
        self.assertIsNone(contrato["aiu"]["administracion"])
        self.assertIsNone(contrato["aiu"]["imprevistos"])
        self.assertIsNone(contrato["aiu"]["utilidad"])
        self.assertEqual(contrato["totales"]["base_gravable"], Decimal("190974.21"))
        self.assertEqual(contrato["totales"]["iva_aiu"], Decimal("36285.10"))
        self.assertIsNone(contrato["totales"]["iva_normal"])

    def test_sin_evidencia_del_xml_no_se_presenta_como_aiu(self):
        # Solo la proporcion IVA/subtotal (sin XML) no da certeza: va a revision, no a IVA_AIU.
        from apps.facturas.services.modalidad_iva_service import ModalidadIvaService

        self.factura.modalidad_iva = Factura.ModalidadIva.NORMAL
        self.factura.save(update_fields=["modalidad_iva"])
        self.assertEqual(ModalidadIvaService.clasificar(self.factura)["modalidad"], "REVISAR")
        self.factura.refresh_from_db()
        contrato = FacturaInterAppAPI.contrato_fiscal(self.factura)
        self.assertNotEqual(contrato["clasificacion_fiscal"], "IVA_AIU")

    def test_no_disponible_incluye_componentes_aiu(self):
        contrato = FacturaInterAppAPI.contrato_fiscal(self.factura)
        self.assertEqual(len(contrato["no_disponible"]), 3)
        self.assertTrue(
            any("administracion/imprevistos/utilidad" in msg for msg in contrato["no_disponible"])
        )


class ContratoFiscalSinClasificacionTests(SintelTestCase):
    def test_factura_sin_iva_queda_sin_clasificacion_explicita(self):
        factura = Factura.objects.create(
            numero="FCN-TEST-SIN-IVA",
            tipo=Factura.TipoFactura.FE,
            naturaleza=Factura.Naturaleza.COMPRA,
            estado=Factura.Estado.ACEPTADA,
            fecha_emision="2026-06-01T10:00:00Z",
            emisor_nit="900333444",
            emisor_razon_social="Proveedor Sin IVA SAS",
            receptor_nit=self.empresa.nit,
            receptor_razon_social=self.empresa.razon_social,
            moneda="COP",
            subtotal=Decimal("50000.00"),
            impuestos=Decimal("0.00"),
            total=Decimal("50000.00"),
            cufe="fake-cufe-sin-iva",
        )
        ItemFactura.objects.create(
            factura=factura,
            descripcion="Producto excluido/exento",
            cantidad=Decimal("1.00"),
            valor_unitario=Decimal("50000.00"),
            porcentaje_iva=Decimal("0.00"),
            valor_iva=Decimal("0.00"),
            subtotal=Decimal("50000.00"),
            total=Decimal("50000.00"),
        )
        factura.refresh_from_db()
        contrato = FacturaInterAppAPI.contrato_fiscal(factura)
        self.assertEqual(contrato["clasificacion_fiscal"], "SIN_CLASIFICACION")
        self.assertEqual(len(contrato["no_disponible"]), 3)
        self.assertTrue(any("Motor de Clasificacion" in msg for msg in contrato["no_disponible"]))
