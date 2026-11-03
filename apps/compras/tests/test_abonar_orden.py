"""Auditoria 2026-11-01 (AUDITORIA_DOMINIOS_FACTURACION.md, opcion C): Compras es la UNICA
duena del proceso de pago de sus facturas -- POST /api/v1/compras/{uuid}/abonar/ (abono
PARCIAL, a diferencia de registrar-pago que siempre liquida el saldo completo). La escritura
real sigue en PagoFacturaService (sin duplicar esa logica), via
OrdenCompraBusinessService.registrar_abono() -> CuentasPagarBusinessService.registrar_abono()."""

from datetime import date
from decimal import Decimal

from apps.compras.models import OrdenCompra, PlantillaOrdenCompra
from apps.compras.services.business_service import OrdenCompraBusinessService
from apps.empresa.models import Sede
from apps.proveedores.models import CuentasPagar, Proveedor
from tests.base import APITestCase


class AbonarOrdenTests(APITestCase):
    def setUp(self):
        super().setUp()
        sede = Sede.objects.create(nombre="Sede Abono Orden")
        proveedor = Proveedor.objects.create(
            razon_social="Proveedor Abono Orden", numero_documento="AB-1", tipo_documento="NIT"
        )
        plantilla = PlantillaOrdenCompra.objects.create(
            nombre="Plantilla Abono Orden",
            prefijo="ABOCOM",
            rango_desde=1,
            rango_hasta=100,
            consecutivo_actual=1,
            vigente=True,
        )
        self.orden = OrdenCompra.objects.create(
            sede=sede,
            proveedor=proveedor,
            plantilla=plantilla,
            fecha=date(2026, 6, 1),
            consecutivo=1,
            numero_documento="ABOCOM-1",
            estado="BORRADOR",
            subtotal=Decimal("10000.00"),
            impuestos=Decimal("1900.00"),
            total=Decimal("11900.00"),
        )
        self.url = f"/api/v1/compras/{self.orden.uuid}/abonar/"

    def test_sin_aprobar_no_hay_obligacion_por_pagar(self):
        r = self.tpost(self.url, {"monto": "1000.00"})
        assert r.status_code == 409, r.content
        assert r.json()["error"] == "sin_cuenta_por_pagar"

    def test_abono_parcial_no_liquida_el_saldo(self):
        ok, _, _ = OrdenCompraBusinessService.aplicar_aprobacion_desde_centro(str(self.orden.uuid))
        assert ok
        r = self.tpost(self.url, {"monto": "4000.00", "observaciones": "anticipo"})
        assert r.status_code == 200, r.content
        cxp = CuentasPagar.objects.get(orden_compra_uuid=self.orden.uuid)
        assert cxp.estado_pago == "PARCIAL"
        assert cxp.valor_pagado == Decimal("4000.00")
        assert cxp.saldo == Decimal("7900.00")
        assert "anticipo" in cxp.observaciones

    def test_abono_sin_monto_es_400(self):
        OrdenCompraBusinessService.aplicar_aprobacion_desde_centro(str(self.orden.uuid))
        r = self.tpost(self.url, {})
        assert r.status_code == 400

    def test_abono_supera_el_saldo_es_400(self):
        OrdenCompraBusinessService.aplicar_aprobacion_desde_centro(str(self.orden.uuid))
        r = self.tpost(self.url, {"monto": "99999.00"})
        assert r.status_code == 400

    def test_visor_no_puede_abonar(self):
        from django.contrib.auth import get_user_model
        from rest_framework.test import APIClient

        OrdenCompraBusinessService.aplicar_aprobacion_desde_centro(str(self.orden.uuid))
        visor = get_user_model().objects.create_user(
            email="visor_abono_compras@test.local", password="x-Clave-123", rol="VISOR"
        )
        client = APIClient()
        client.force_authenticate(user=visor)
        r = client.post(self.url, {"monto": "100.00"}, format="json")
        assert r.status_code == 403
