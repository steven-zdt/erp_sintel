"""Auditoria 2026-11-01 (AUDITORIA_DOMINIOS_FACTURACION.md, opcion C): Ventas es la UNICA
duena del proceso de pago de sus facturas -- POST /api/v1/ventas/{uuid}/abonar/ y
.../pagar-completamente/ (antes vivian en Facturas). La escritura real sigue en
PagoFacturaService (sin duplicar esa logica), via VentaBusinessService.registrar_abono()."""

from decimal import Decimal

from apps.clientes.models import Cliente
from apps.facturas.models import Factura
from apps.ventas.models import Venta
from tests.base import APITestCase

VENTAS = "/api/v1/ventas/"


class AbonarPagarCompletamenteVentasTests(APITestCase):
    def setUp(self):
        super().setUp()
        self.cliente = Cliente.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento="ABV-CLI-1",
            razon_social="Cliente Abonos SAS",
            regimen_tributario="ORDINARIO",
        )

    def _venta_con_factura(self, numero, total="1000.00"):
        factura = Factura.objects.create(
            numero=numero,
            consecutivo=1,
            fecha_emision="2026-06-01",
            emisor_nit=self.empresa.nit,
            emisor_razon_social=self.empresa.razon_social,
            receptor_nit=self.cliente.numero_documento,
            receptor_razon_social=self.cliente.razon_social,
            naturaleza=Factura.Naturaleza.VENTA,
            estado=Factura.Estado.ACEPTADA,
            cliente_uuid=self.cliente.uuid,
            total=Decimal(total),
        )
        venta = Venta.objects.create(
            cliente=self.cliente,
            fecha_emision="2026-06-01",
            numero_factura=numero,
            subtotal=Decimal(total),
            total_neto=Decimal(total),
            estado=Venta.Estado.FACTURADA_DIAN,
            factura_asociada=factura,
        )
        return venta, factura

    def _url(self, venta, accion):
        return f"{VENTAS}{venta.uuid}/{accion}/"

    def test_abonar_registra_el_pago_en_la_factura(self):
        venta, factura = self._venta_con_factura("ABV-1")
        r = self.api_client.post(self._url(venta, "abonar"), {"monto": "400.00"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        factura.refresh_from_db()
        self.assertEqual(factura.valor_pagado, Decimal("400.00"))
        self.assertEqual(factura.estado_pago, Factura.EstadoPago.PAGO_PARCIAL)

    def test_abonar_sin_factura_vinculada_es_404(self):
        venta = Venta.objects.create(
            cliente=self.cliente,
            fecha_emision="2026-06-01",
            subtotal=Decimal("100.00"),
            total_neto=Decimal("100.00"),
        )
        r = self.api_client.post(self._url(venta, "abonar"), {"monto": "10.00"}, format="json")
        self.assertEqual(r.status_code, 404)

    def test_abonar_sin_monto_es_400(self):
        venta, _factura = self._venta_con_factura("ABV-2")
        r = self.api_client.post(self._url(venta, "abonar"), {}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_pagar_completamente_liquida_el_saldo(self):
        venta, factura = self._venta_con_factura("ABV-3")
        r = self.api_client.post(self._url(venta, "pagar-completamente"), {}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        factura.refresh_from_db()
        self.assertEqual(factura.valor_pagado, Decimal("1000.00"))
        self.assertEqual(factura.estado_pago, Factura.EstadoPago.PAGADA)

    def test_pagar_completamente_sin_saldo_es_400(self):
        venta, _factura = self._venta_con_factura("ABV-4")
        self.api_client.post(self._url(venta, "pagar-completamente"), {}, format="json")
        r2 = self.api_client.post(self._url(venta, "pagar-completamente"), {}, format="json")
        self.assertEqual(r2.status_code, 400)
        self.assertEqual(r2.json().get("error"), "sin_saldo")

    def test_visor_no_puede_abonar(self):
        from django.contrib.auth import get_user_model
        from rest_framework.test import APIClient

        venta, _factura = self._venta_con_factura("ABV-5")
        visor = get_user_model().objects.create_user(
            email="visor_abono_ventas@test.local", password="x-Clave-123", rol="VISOR"
        )
        client = APIClient()
        client.force_authenticate(user=visor)
        r = client.post(self._url(venta, "abonar"), {"monto": "100.00"}, format="json")
        self.assertEqual(r.status_code, 403)
