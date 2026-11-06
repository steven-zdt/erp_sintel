"""
CXP-008 (corregido, CHECKLIST_PRUEBAS_INTEGRALES_v2.95.md / memoria.md
2026-11-06): anular una Factura de COMPRA con una CuentasPagar materializada
(generada al registrar un abono, ver CuentasPagarBusinessService
._materializar_desde_factura) y saldo > 0 pendiente dejaba la obligacion
activa -- la CxP nunca se tocaba. FacturaViewSet.cambiar_estado() ahora llama
a FacturaBusinessService.reversar_cxp_por_anulacion() tras una transicion real
a ANULADA.
"""

from decimal import Decimal

from rest_framework import status

from apps.facturas.models import Factura
from apps.proveedores.models import CuentasPagar, Proveedor
from apps.proveedores.services.business_service import CuentasPagarBusinessService
from tests.base import SintelTestCase


class Cxp008AnularFacturaCierraCxpTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        self.proveedor = Proveedor.objects.create(
            razon_social="Proveedor CXP008",
            numero_documento="CXP008-1",
            tipo_documento="NIT",
        )
        self.factura = Factura.objects.create(
            numero="FA-CXP008-1",
            consecutivo=1,
            naturaleza=Factura.Naturaleza.COMPRA,
            fecha_emision="2026-06-15T00:00:00Z",
            emisor_nit=self.proveedor.numero_documento,
            emisor_razon_social=self.proveedor.razon_social,
            proveedor_uuid=self.proveedor.uuid,
            receptor_nit=self.empresa.nit,
            receptor_razon_social=self.empresa.razon_social,
            estado=Factura.Estado.ACEPTADA,
            total=Decimal("1000.00"),
        )

    def test_anular_factura_sin_cxp_materializada_no_falla(self):
        """Sin ningun abono registrado nunca existio CuentasPagar -- nada que cerrar."""
        resp = self.api_client.post(
            f"/api/v1/facturas/{self.factura.uuid}/cambiar-estado/",
            {"estado": "ANULADA"},
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.content)
        self.assertEqual(CuentasPagar.objects.count(), 0)

    def test_anular_factura_con_cxp_materializada_la_marca_anulada(self):
        CuentasPagarBusinessService.registrar_abono(str(self.factura.uuid), Decimal("300.00"), "")
        cxp = CuentasPagar.objects.get(factura_uuid=self.factura.uuid)
        self.assertFalse(cxp.anulada)
        self.assertEqual(cxp.saldo, Decimal("700.00"))

        resp = self.api_client.post(
            f"/api/v1/facturas/{self.factura.uuid}/cambiar-estado/",
            {"estado": "ANULADA"},
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.content)

        cxp.refresh_from_db()
        self.assertTrue(cxp.anulada)
        # El saldo pendiente no se reescribe -- queda como evidencia de lo
        # que faltaba cuando se anulo.
        self.assertEqual(cxp.saldo, Decimal("700.00"))

    def test_anular_factura_pagada_no_marca_cxp_anulada(self):
        CuentasPagarBusinessService.registrar_abono(str(self.factura.uuid), Decimal("1000.00"), "")
        cxp = CuentasPagar.objects.get(factura_uuid=self.factura.uuid)
        self.assertEqual(cxp.estado_pago, "PAGADA")

        resp = self.api_client.post(
            f"/api/v1/facturas/{self.factura.uuid}/cambiar-estado/",
            {"estado": "ANULADA"},
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.content)

        cxp.refresh_from_db()
        self.assertFalse(cxp.anulada)
