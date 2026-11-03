"""
Facturas con AIU (Administracion, Imprevistos, Utilidad): el IVA va solo sobre la utilidad.

Regresion (2026-10-31): las ventas vinculadas a FST355, FST376, FST382 y FST384 quedaban con IVA = subtotal x 19 %
(FST355: 725.701,96 y total 4.545.185,96) aunque la factura fiscal tiene 36.285,10 y 3.855.769,10. Ahora la venta
toma los totales de la factura al vincularse, y `analisis_iva` distingue la factura AIU de la normal.
"""

from decimal import Decimal

from apps.contabilidad.models import Retencion
from apps.empresa.models import Empresa
from apps.facturas.models import Factura, ItemFactura
from apps.facturas.services.aiu import analisis_iva
from apps.ventas.models import Venta
from apps.ventas.services.business_service import FacturaVentaSyncService
from tests.base import SintelTestCase


def _factura(numero, subtotal, iva, tarifas=("19.00",), receptor_nit="901761387"):
    empresa = Empresa.get_solo()
    f = Factura.objects.create(
        numero=numero,
        consecutivo=int("".join(ch for ch in numero if ch.isdigit()) or 1),
        tipo=Factura.TipoFactura.FE,
        naturaleza=Factura.Naturaleza.VENTA,
        estado=Factura.Estado.ACEPTADA,
        fecha_emision="2026-01-21",
        emisor_nit=empresa.nit,
        emisor_razon_social=empresa.razon_social,
        receptor_nit=receptor_nit,
        receptor_razon_social="CONJUNTO AIU",
        subtotal=Decimal(subtotal),
        impuestos=Decimal(iva),
        total=Decimal(subtotal) + Decimal(iva),
    )
    parte = Decimal(subtotal) / len(tarifas)
    for i, t in enumerate(tarifas):
        ItemFactura.objects.create(
            factura=f,
            descripcion=f"Linea {i}",
            cantidad=Decimal("1"),
            valor_unitario=parte,
            porcentaje_iva=Decimal(t),
            valor_iva=Decimal(iva) / len(tarifas),
        )
    return f


class AnalisisIvaTests(SintelTestCase):
    def test_fst355_es_aiu_con_iva_sobre_la_utilidad(self):
        a = analisis_iva(_factura("FST355", "3819484.00", "36285.10"))
        self.assertTrue(a["es_aiu"])
        self.assertEqual(a["tarifa"], Decimal("19.00"))
        self.assertEqual(a["base_gravable"], Decimal("190974.21"))
        self.assertEqual(a["porcentaje_gravado"], Decimal("5.00"))

    def test_factura_normal_no_es_aiu(self):
        a = analisis_iva(_factura("FST356", "10000000.00", "1900000.00"))
        self.assertFalse(a["es_aiu"])
        self.assertEqual(a["base_gravable"], Decimal("10000000.00"))

    def test_varias_tarifas_no_se_confunden_con_aiu(self):
        a = analisis_iva(_factura("FST900", "200.00", "24.00", tarifas=("19.00", "5.00")))
        self.assertFalse(a["es_aiu"])

    def test_sin_iva(self):
        self.assertFalse(
            analisis_iva(_factura("FST901", "500.00", "0.00", tarifas=("0",)))["es_aiu"]
        )

    def test_linea_excluida_mezclada_no_se_confunde_con_aiu(self):
        """Hallazgo real 2026-11-03 (PLAN_ACCION_AUDITORIA_FACTURAS.md, usando facturas AIU ya
        procesadas como ejemplo): 18 de 24 facturas reales marcadas AIU eran en realidad facturas
        normales con una linea excluida/exenta (0 %) mezclada con una linea gravada -- p. ej. una
        cuenta de celular ("Valor de tu plan" 19 % + "Total Cargos Excluidos" 0 %, caso real
        BEC518493433) o una suscripcion de software con un cargo de certificado aparte. Antes del
        fix, `analisis_iva` ignoraba las tarifas en 0 % al decidir "una sola tarifa" y las
        clasificaba como AIU."""
        a = analisis_iva(_factura("FST902", "100890.00", "17100.00", tarifas=("19.00", "0.00")))
        self.assertFalse(a["es_aiu"])


class VentaTomaLosTotalesDeLaFacturaTests(SintelTestCase):
    def test_sincronizar_factura_aiu_crea_la_venta_con_sus_totales(self):
        f = _factura("FST355", "3819484.00", "36285.10")

        FacturaVentaSyncService.sincronizar_una(str(f.uuid))

        v = Venta.objects.get(factura_asociada=f)
        self.assertEqual(v.estado, Venta.Estado.FACTURADA_DIAN)
        self.assertEqual(v.subtotal, Decimal("3819484.00"))
        self.assertEqual(v.impuestos, Decimal("36285.10"))
        self.assertEqual(v.total_neto, Decimal("3855769.10"))

    def test_la_retencion_de_iva_usa_el_iva_real(self):
        from apps.clientes.models import Cliente
        from apps.contabilidad.services.retenciones_service import RetencionesService

        cliente = Cliente.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento="901761387",
            razon_social="CONJUNTO AIU",
            regimen_tributario="ORDINARIO",
            es_retenedor=True,
            aplica_reteiva=True,
            reteiva_porcentaje=Decimal("15"),
        )
        RetencionesService.sincronizar_configuracion_tercero(
            tercero=cliente, tipo_tercero="CLIENTE", naturaleza="VENTA"
        )
        f = _factura("FST355", "3819484.00", "36285.10")
        f.cliente_uuid = cliente.uuid
        f.save(update_fields=["cliente_uuid"])

        FacturaVentaSyncService.sincronizar_una(str(f.uuid))

        v = Venta.objects.get(factura_asociada=f)
        reteiva = Retencion.objects.get(
            documento_origen_app="ventas", documento_origen_id=v.id, tipo="RETEIVA"
        )
        self.assertEqual(reteiva.base, Decimal("36285.10"))
        self.assertEqual(reteiva.monto, Decimal("5442.77"))
