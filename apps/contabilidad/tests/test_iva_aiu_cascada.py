"""
IVA AIU en cascada hasta Contabilidad (decision del usuario 2026-11-20): la modalidad que Facturas detecta al
cargar el XML (NORMAL / AIU / REVISAR) llega al asiento. Una factura AIU se contabiliza con sus montos de cabecera
y la linea de IVA lleva la base gravable real (la utilidad); una factura con la modalidad por confirmar (REVISAR)
no se contabiliza sola ni a mano hasta que un ADMIN la confirme en Facturas.
"""

from decimal import Decimal
from io import StringIO
from types import SimpleNamespace

from django.core.management import call_command
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.contabilidad.integracion.contabilizador import Contabilizador
from apps.contabilidad.integracion.extractores.facturas import ExtractorFacturas
from apps.contabilidad.services.business_service import ContabilidadBusinessService
from apps.facturas.models import Factura
from tests.base import SintelTestCase

D = Decimal


class IvaAiuCascadaContabilidadTests(SintelTestCase):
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
        self.n = 0

    def _factura(self, naturaleza="VENTA", modalidad="NORMAL", base_aiu=None):
        self.n += 1
        # Contrato AIU real (FST355): 3.819.484 de contrato, IVA 19 % solo sobre la utilidad 190.974,20
        return Factura.objects.create(
            numero=f"AIUC{self.n}",
            prefijo="AIUC",
            consecutivo=self.n,
            tipo="FE",
            estado="ACEPTADA",
            naturaleza=naturaleza,
            fecha_emision=timezone.now(),
            emisor_nit="901123299",
            emisor_razon_social="SINTEL",
            receptor_nit="901761387",
            receptor_razon_social="Cliente AIU",
            subtotal=D("3819484.00"),
            impuestos=D("36285.10"),
            total=D("3855769.10"),
            modalidad_iva=modalidad,
            aiu_base_gravable=base_aiu,
        )

    def _dto(self, factura):
        return next(
            (
                d
                for d in ExtractorFacturas().extraer_pendientes()
                if d.documento_origen.modelo == "Factura" and d.documento_origen.id == factura.id
            ),
            None,
        )

    def test_factura_aiu_lleva_la_utilidad_como_base_del_iva(self):
        factura = self._factura(modalidad="AIU", base_aiu=D("190974.20"))
        dto = self._dto(factura)
        self.assertIn("(IVA AIU)", dto.descripcion)
        iva = next(ln for ln in dto.lineas if ln.concepto == "IVA_GENERADO")
        self.assertEqual(iva.monto, D("36285.10"))
        self.assertEqual(iva.subtotal, D("190974.20"))

        asiento = Contabilizador().contabilizar(dto)
        mov_iva = asiento.movimientos.get(iva_generado__gt=0)
        self.assertEqual(mov_iva.base_iva, D("190974.20"))
        self.assertEqual(mov_iva.haber, D("36285.10"))
        # los montos del asiento no cambian: ingreso = contrato completo
        self.assertEqual(sum(m.debe for m in asiento.movimientos.all()), D("3855769.10"))

    def test_compra_aiu_lleva_la_utilidad_como_base_del_iva_descontable(self):
        factura = self._factura(naturaleza="COMPRA", modalidad="AIU", base_aiu=D("190974.20"))
        asiento = Contabilizador().contabilizar(self._dto(factura))
        self.assertEqual(asiento.movimientos.get(iva_descontable__gt=0).base_iva, D("190974.20"))

    def test_factura_normal_no_inventa_la_base(self):
        asiento = Contabilizador().contabilizar(self._dto(self._factura()))
        self.assertEqual(asiento.movimientos.get(iva_generado__gt=0).base_iva, D("0"))
        self.assertNotIn("(IVA AIU)", asiento.descripcion)

    def test_factura_por_revisar_no_se_contabiliza_sola(self):
        factura = self._factura(modalidad="REVISAR", base_aiu=D("190974.20"))
        self.assertIsNone(self._dto(factura))

    def test_factura_por_revisar_aparece_en_pendientes_con_su_bloqueo(self):
        factura = self._factura(modalidad="REVISAR")
        resp = self.api_client.get("/api/v1/contabilidad/pendientes/")
        self.assertEqual(resp.status_code, 200)
        datos = resp.json()
        filas = datos["results"] if isinstance(datos, dict) else datos
        fila = next(f for f in filas if f["numero"] == factura.numero)
        self.assertEqual(fila["modalidad_iva"], "REVISAR")
        self.assertIn("modalidad del IVA", fila["bloqueo"])

    def test_factura_por_revisar_no_se_contabiliza_a_mano(self):
        factura = self._factura(modalidad="REVISAR")
        dto = SimpleNamespace(
            app_label="facturas",
            modelo="Factura",
            documento_id=factura.id,
            documento_numero=factura.numero,
        )
        with self.assertRaises(ValidationError) as ctx:
            ContabilidadBusinessService().contabilizar_documento_manual(dto)
        self.assertIn("modalidad del IVA", str(ctx.exception))

    def test_al_confirmarla_se_contabiliza(self):
        factura = self._factura(modalidad="REVISAR")
        Factura.objects.filter(pk=factura.pk).update(modalidad_iva="NORMAL")
        self.assertIsNotNone(self._dto(factura))

    def test_compra_con_inc_solo_descuenta_el_iva_del_xml(self):
        factura = self._factura(naturaleza="COMPRA")
        Factura.objects.filter(pk=factura.pk).update(
            subtotal=D("161411.00"),
            impuestos=D("31453.00"),
            total=D("192864.00"),
            iva_xml=D("30668.00"),
        )
        dto = self._dto(factura)
        lineas = {ln.concepto: ln.monto for ln in dto.lineas}
        self.assertEqual(lineas["IVA_DESCONTABLE"], D("30668.00"))
        self.assertEqual(lineas["GASTO_GENERAL"], D("162196.00"))  # 161.411 + INC 785
        asiento = Contabilizador().contabilizar(dto)
        self.assertEqual(asiento.movimientos.get(iva_descontable__gt=0).debe, D("30668.00"))

    # Auditoria de ventas 2026-12-03: IVA generado = el del XML; otros impuestos mezclados no se contabilizan solos.

    def test_venta_normal_usa_el_iva_del_xml(self):
        factura = self._factura(modalidad="NORMAL")
        Factura.objects.filter(pk=factura.pk).update(
            subtotal=D("1000000.00"),
            impuestos=D("190000.00"),
            total=D("1190000.00"),
            iva_xml=D("190000.00"),
        )
        dto = self._dto(factura)
        lineas = {ln.concepto: ln.monto for ln in dto.lineas}
        self.assertEqual(lineas["IVA_GENERADO"], D("190000.00"))

    def test_venta_con_otros_impuestos_en_la_cabecera_no_se_contabiliza_sola(self):
        from apps.contabilidad.integracion.extractores.facturas import motivo_bloqueo_iva_venta

        factura = self._factura(modalidad="NORMAL")
        Factura.objects.filter(pk=factura.pk).update(
            subtotal=D("1000000.00"),
            impuestos=D("200000.00"),
            total=D("1200000.00"),
            iva_xml=D("190000.00"),
        )
        factura.refresh_from_db()
        self.assertIn("INC", motivo_bloqueo_iva_venta(factura))
        numeros = [d.documento_numero for d in ExtractorFacturas().extraer_pendientes()]
        self.assertNotIn(factura.numero, numeros)

    def test_venta_sin_xml_usa_la_cabecera(self):
        from apps.contabilidad.integracion.extractores.facturas import motivo_bloqueo_iva_venta

        factura = self._factura(modalidad="NORMAL")
        self.assertIsNone(factura.iva_xml)
        self.assertIsNone(motivo_bloqueo_iva_venta(factura))
