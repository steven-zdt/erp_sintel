"""
ExtractorFacturas: ajuste al peso por redondeo del emisor y omision de facturas de cero pesos.

Las facturas electronicas reales traen subtotal + impuestos distinto del total en pesos
sueltos; antes el Contabilizador las rechazaba con "Asiento no cuadra".
"""

from decimal import Decimal
from io import StringIO

from django.core.management import call_command
from django.utils import timezone

from apps.contabilidad.integracion.extractores.facturas import (
    TOLERANCIA_REDONDEO,
    ExtractorFacturas,
)
from apps.contabilidad.models import AsientoContable, PeriodoContable
from apps.facturas.models import Factura, NotaCredito
from tests.base import SintelTestCase

D = Decimal


def _lineas(dto):
    return {(ln.concepto, ln.lado): ln.monto for ln in dto.lineas}


class _FacturasBase(SintelTestCase):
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

    def _factura(self, naturaleza, subtotal, impuestos, total):
        self.n += 1
        return Factura.objects.create(
            numero=f"RDN{self.n}",
            prefijo="RDN",
            consecutivo=self.n,
            tipo="FE",
            estado="ACEPTADA",
            naturaleza=naturaleza,
            fecha_emision=self.ahora,
            emisor_nit="900555001",
            emisor_razon_social="Emisor RDN",
            receptor_nit="800555001",
            receptor_razon_social="Receptor RDN",
            subtotal=D(subtotal),
            impuestos=D(impuestos),
            total=D(total),
        )


class ExtractorFacturasRedondeoTests(_FacturasBase):
    def _dto(self, factura):
        dtos = [
            d
            for d in ExtractorFacturas().extraer_pendientes()
            if d.documento_origen.id == factura.id and d.documento_origen.modelo == "Factura"
        ]
        return dtos[0] if dtos else None

    def test_compra_con_total_mayor_agrega_ajuste_al_debe(self):
        # 1672.27 + 317.73 = 1990.00 pero el emisor declara 2000.00
        dto = self._dto(self._factura("COMPRA", "1672.27", "317.73", "2000.00"))
        lineas = _lineas(dto)
        self.assertEqual(lineas[("AJUSTE_REDONDEO_GASTO", "DEBE")], D("10.00"))
        debe = sum(ln.monto for ln in dto.lineas if ln.lado == "DEBE")
        haber = sum(ln.monto for ln in dto.lineas if ln.lado == "HABER")
        self.assertEqual(debe, haber)

    def test_compra_con_total_menor_agrega_ajuste_al_haber(self):
        dto = self._dto(self._factura("COMPRA", "1000.00", "190.00", "1180.00"))
        # DEBE = 1190, HABER = 1180 -> falta 10 al HABER (ingreso)
        self.assertEqual(_lineas(dto)[("AJUSTE_REDONDEO_INGRESO", "HABER")], D("10.00"))

    def test_venta_descuadrada_se_ajusta(self):
        dto = self._dto(self._factura("VENTA", "100000.00", "19000.00", "119020.00"))
        self.assertEqual(_lineas(dto)[("AJUSTE_REDONDEO_INGRESO", "HABER")], D("20.00"))

    def test_factura_cuadrada_no_agrega_ajuste(self):
        dto = self._dto(self._factura("COMPRA", "1000.00", "190.00", "1190.00"))
        self.assertFalse([ln for ln in dto.lineas if ln.concepto.startswith("AJUSTE_REDONDEO")])

    def test_descuadre_sobre_la_tolerancia_no_se_ajusta(self):
        total = D("1190.00") + TOLERANCIA_REDONDEO + D("1")
        dto = self._dto(self._factura("COMPRA", "1000.00", "190.00", str(total)))
        self.assertFalse([ln for ln in dto.lineas if ln.concepto.startswith("AJUSTE_REDONDEO")])

    def test_factura_de_cero_pesos_se_omite(self):
        self.assertIsNone(self._dto(self._factura("COMPRA", "0", "0", "0")))

    def test_nota_credito_descuadrada_se_ajusta(self):
        factura = self._factura("COMPRA", "1000.00", "190.00", "1190.00")
        nota = NotaCredito.objects.create(
            factura=factura,
            numero="NC-RDN1",
            fecha_emision=self.ahora,
            subtotal=D("100.00"),
            impuestos=D("19.00"),
            total=D("120.00"),
        )
        dto = next(
            d
            for d in ExtractorFacturas().extraer_pendientes()
            if d.documento_origen.modelo == "NotaCredito" and d.documento_origen.id == nota.id
        )
        debe = sum(ln.monto for ln in dto.lineas if ln.lado == "DEBE")
        haber = sum(ln.monto for ln in dto.lineas if ln.lado == "HABER")
        self.assertEqual(debe, haber)

    def test_contabiliza_end_to_end_y_el_asiento_cuadra(self):
        factura = self._factura("COMPRA", "1672.27", "317.73", "2000.00")
        ExtractorFacturas().contabilizar_pendientes()
        asiento = AsientoContable.objects.get(
            documento_origen_app="facturas",
            documento_origen_modelo="Factura",
            documento_origen_id=factura.id,
        )
        self.assertEqual(asiento.total_debe, asiento.total_haber)
        self.assertEqual(asiento.total_debe, D("2000.00"))
        self.assertTrue(PeriodoContable.objects.exists())


class ExtractorFacturasAnuladasPorNotaTests(_FacturasBase):
    """Una factura anulada (en total) por notas credito no se contabiliza, ni sus notas."""

    def _nota(self, factura, total, n):
        return NotaCredito.objects.create(
            factura=factura,
            numero=f"NC-ANU{n}",
            fecha_emision=self.ahora,
            subtotal=D(total) / D("1.19"),
            impuestos=D(total) - D(total) / D("1.19"),
            total=D(total),
        )

    def _pendientes(self):
        return {
            (d.documento_origen.modelo, d.documento_origen.id)
            for d in ExtractorFacturas().extraer_pendientes()
        }

    def test_anulacion_total_omite_factura_y_nota(self):
        for naturaleza in ("COMPRA", "VENTA"):
            factura = self._factura(naturaleza, "1000.00", "190.00", "1190.00")
            nota = self._nota(factura, "1190.00", naturaleza)
            pendientes = self._pendientes()
            self.assertNotIn(("Factura", factura.id), pendientes)
            self.assertNotIn(("NotaCredito", nota.id), pendientes)

    def test_nota_parcial_se_contabiliza_con_su_factura(self):
        factura = self._factura("COMPRA", "1000.00", "190.00", "1190.00")
        nota = self._nota(factura, "500.00", "P")
        pendientes = self._pendientes()
        self.assertIn(("Factura", factura.id), pendientes)
        self.assertIn(("NotaCredito", nota.id), pendientes)

    def test_anulacion_no_genera_asientos_al_contabilizar(self):
        factura = self._factura("COMPRA", "1000.00", "190.00", "1190.00")
        self._nota(factura, "1190.00", "E2E")
        ExtractorFacturas().contabilizar_pendientes()
        self.assertFalse(AsientoContable.objects.filter(documento_origen_app="facturas").exists())
