"""G4-02 / G10-01: una solicitud de compra migrada nace ATENDIDA y el selector de ordenes no la ofrece."""

from decimal import Decimal

from apps.compras.requisiciones.models import RequisicionCompra
from apps.compras.services.business_service import OrdenCompraBusinessService
from apps.empresa.models import Sede
from apps.facturas.models import Factura, ItemFactura
from tests.base import APITestCase


class RequisicionMigradaSinSaldoTests(APITestCase):
    def test_requisicion_migrada_no_aparece_en_disponibles_para_orden(self):
        Sede.objects.create(nombre="Sede G402")
        f = Factura.objects.create(
            numero="G402-1",
            prefijo="G402",
            consecutivo=1,
            tipo=Factura.TipoFactura.FE,
            naturaleza=Factura.Naturaleza.COMPRA,
            estado=Factura.Estado.ACEPTADA,
            fecha_emision="2026-06-01T10:00:00Z",
            emisor_nit="900777111",
            emisor_razon_social="Proveedor G402",
            receptor_nit=self.empresa.nit,
            receptor_razon_social=self.empresa.razon_social,
            moneda="COP",
            subtotal=Decimal("100.00"),
            impuestos=Decimal("0.00"),
            total=Decimal("100.00"),
            cufe="fake-cufe-g402-1",
        )
        ItemFactura.objects.create(
            factura=f,
            descripcion="Insumo",
            cantidad=Decimal("1.00"),
            valor_unitario=Decimal("100.00"),
            porcentaje_iva=Decimal("0.00"),
            valor_iva=Decimal("0.00"),
            subtotal=Decimal("100.00"),
            total=Decimal("100.00"),
        )
        f.refresh_from_db()
        orden = OrdenCompraBusinessService.crear_requisicion_y_orden_desde_factura_compra(
            f, self.perfil
        )
        req = orden.requisiciones_vinculadas.get().requisicion
        assert req.estado == RequisicionCompra.Estado.ATENDIDA

        # Aunque este en un estado que permite ordenes, sin saldo no se ofrece.
        RequisicionCompra.objects.filter(pk=req.pk).update(estado="APROBADA")
        r = self.api_client.get("/api/v1/compras/requisiciones/disponibles-para-orden/")
        assert r.status_code == 200
        assert str(req.uuid) not in [x["uuid"] for x in r.json()]
