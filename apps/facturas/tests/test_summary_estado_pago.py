"""Fase 0 de PLAN_SSOT_PAGOS_FACTURACION.md: GET /api/v1/facturas/summary/ desglosa cantidad
y valor bruto por estado de pago (NO_PAGADA/PAGO_PARCIAL/PAGADA) y el saldo pendiente
aproximado (suma de NO_PAGADA + PAGO_PARCIAL), por naturaleza (ventas/compras)."""

from decimal import Decimal

from django.utils import timezone

from apps.facturas.models import Factura
from tests.base import APITestCase

D = Decimal


class SummaryEstadoPagoTests(APITestCase):
    def setUp(self):
        super().setUp()
        self.n = 0
        self.ahora = timezone.now()

    def _factura(self, naturaleza, estado_pago, total):
        self.n += 1
        return Factura.objects.create(
            numero=f"SEP{self.n}",
            prefijo="SEP",
            consecutivo=self.n,
            tipo="FE",
            estado="ACEPTADA",
            estado_pago=estado_pago,
            naturaleza=naturaleza,
            fecha_emision=self.ahora,
            emisor_nit="900777002",
            emisor_razon_social="Emisor",
            receptor_nit="800777002",
            receptor_razon_social="Receptor",
            subtotal=D(total) / D("1.19"),
            impuestos=D(total) - D(total) / D("1.19"),
            total=D(total),
        )

    def _resumen(self):
        resp = self.api_client.get("/api/v1/facturas/summary/")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.json()

    def test_desglose_por_estado_pago_y_saldo_pendiente(self):
        self._factura("VENTA", "NO_PAGADA", "1000.00")
        self._factura("VENTA", "NO_PAGADA", "500.00")
        self._factura("VENTA", "PAGO_PARCIAL", "2000.00")
        self._factura("VENTA", "PAGADA", "3000.00")
        self._factura("COMPRA", "PAGADA", "800.00")

        body = self._resumen()
        ventas = body["ventas"]["por_estado_pago"]
        self.assertEqual(ventas["NO_PAGADA"], {"cantidad": 2, "valor": "1500.00"})
        self.assertEqual(ventas["PAGO_PARCIAL"], {"cantidad": 1, "valor": "2000.00"})
        self.assertEqual(ventas["PAGADA"], {"cantidad": 1, "valor": "3000.00"})
        # saldo_pendiente = NO_PAGADA + PAGO_PARCIAL (aproximado por el total de la factura)
        self.assertEqual(body["ventas"]["saldo_pendiente"], "3500.00")

        compras = body["compras"]["por_estado_pago"]
        self.assertEqual(compras["NO_PAGADA"], {"cantidad": 0, "valor": "0.00"})
        self.assertEqual(compras["PAGADA"], {"cantidad": 1, "valor": "800.00"})
        self.assertEqual(body["compras"]["saldo_pendiente"], "0.00")

    def test_factura_anulada_no_entra_en_el_desglose(self):
        anulada = self._factura("VENTA", "NO_PAGADA", "1000.00")
        anulada.estado = "ANULADA"
        anulada.save(update_fields=["estado"])

        body = self._resumen()
        ventas = body["ventas"]["por_estado_pago"]
        self.assertEqual(ventas["NO_PAGADA"], {"cantidad": 0, "valor": "0.00"})
        self.assertEqual(body["ventas"]["saldo_pendiente"], "0.00")

    def test_sin_facturas_el_desglose_viene_en_cero(self):
        body = self._resumen()
        for naturaleza in ("ventas", "compras"):
            for estado in ("NO_PAGADA", "PAGO_PARCIAL", "PAGADA"):
                self.assertEqual(
                    body[naturaleza]["por_estado_pago"][estado], {"cantidad": 0, "valor": "0.00"}
                )
            self.assertEqual(body[naturaleza]["saldo_pendiente"], "0.00")
