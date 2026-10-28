"""Pago rapido desde Compras: la orden aprobada se salda por completo en su Cuenta por Pagar."""

from datetime import date
from decimal import Decimal

from apps.compras.models import OrdenCompra, PlantillaOrdenCompra
from apps.compras.services.business_service import OrdenCompraBusinessService
from apps.empresa.models import Sede
from apps.proveedores.models import CuentasPagar, Proveedor
from tests.base import APITestCase


class PagoRapidoOrdenTests(APITestCase):
    def setUp(self):
        super().setUp()
        sede = Sede.objects.create(nombre="Sede Pago Rapido")
        proveedor = Proveedor.objects.create(
            razon_social="Proveedor Pago Rapido", numero_documento="PR-1", tipo_documento="NIT"
        )
        plantilla = PlantillaOrdenCompra.objects.create(
            nombre="Plantilla Pago Rapido",
            prefijo="PAGORAP",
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
            numero_documento="PAGORAP-1",
            estado="BORRADOR",
            subtotal=Decimal("10000.00"),
            impuestos=Decimal("1900.00"),
            total=Decimal("11900.00"),
        )
        self.url = f"/api/v1/compras/{self.orden.uuid}/registrar-pago/"

    def test_sin_aprobar_no_hay_obligacion_por_pagar(self):
        r = self.tpost(self.url, {})
        assert r.status_code == 409, r.content
        assert r.json()["error"] == "sin_cuenta_por_pagar"

    def test_orden_aprobada_se_paga_por_completo_una_sola_vez(self):
        ok, _, _ = OrdenCompraBusinessService.aplicar_aprobacion_desde_centro(str(self.orden.uuid))
        assert ok
        r = self.tpost(self.url, {"observaciones": "transferencia enero"})
        assert r.status_code == 200, r.content
        cxp = CuentasPagar.objects.get(orden_compra_uuid=self.orden.uuid)
        assert cxp.estado_pago == "PAGADA" and cxp.saldo == Decimal("0.00")
        assert "transferencia enero" in cxp.observaciones
        assert self.tpost(self.url, {}).status_code == 409
