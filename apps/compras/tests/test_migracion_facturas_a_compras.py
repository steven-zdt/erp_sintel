"""
Auditoria 2026-11-03 (AUDITORIA_DOMINIOS_FACTURACION.md, seguimiento):
Compras nunca tuvo el equivalente de `VentaBusinessService.crear_venta_
desde_factura()` + `migrar_facturas_a_ventas`, asi que ninguna Factura
naturaleza COMPRA real quedaba con una OrdenCompra que mostrara la tarjeta
"Pagos" ni el boton editar. Este archivo prueba el pipeline espejo:
`OrdenCompraBusinessService.crear_requisicion_y_orden_desde_factura_
compra()` + el management command `migrar_facturas_a_compras`.
"""

from decimal import Decimal
from io import StringIO

from django.core.management import call_command

from apps.compras.models import OrdenCompra
from apps.compras.requisiciones.models import RequisicionCompra
from apps.compras.services.business_service import OrdenCompraBusinessService
from apps.empresa.models import Sede
from apps.facturas.models import Factura, ItemFactura
from tests.base import SintelTestCase


class CrearRequisicionYOrdenDesdeFacturaCompraTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        self.sede = Sede.objects.create(nombre="Sede Migracion Compras")
        self.factura = Factura.objects.create(
            numero="MIGCOM-TEST-1",
            prefijo="MIGCOM",
            consecutivo=1,
            tipo=Factura.TipoFactura.FE,
            naturaleza=Factura.Naturaleza.COMPRA,
            estado=Factura.Estado.ACEPTADA,
            fecha_emision="2026-06-01T10:00:00Z",
            emisor_nit="900555111",
            emisor_razon_social="Proveedor Migracion SAS",
            receptor_nit=self.empresa.nit,
            receptor_razon_social=self.empresa.razon_social,
            moneda="COP",
            subtotal=Decimal("100000.00"),
            impuestos=Decimal("19000.00"),
            total=Decimal("119000.00"),
            cufe="fake-cufe-migcom-test-1",
        )
        ItemFactura.objects.create(
            factura=self.factura,
            descripcion="Insumo de prueba",
            cantidad=Decimal("2.00"),
            valor_unitario=Decimal("50000.00"),
            porcentaje_iva=Decimal("19.00"),
            valor_iva=Decimal("19000.00"),
            subtotal=Decimal("100000.00"),
            total=Decimal("119000.00"),
        )
        # fecha_emision llega como str hasta que se recarga de BD (mismo
        # patron que VentaBusinessService.crear_venta_desde_factura: en
        # produccion la Factura siempre viene de un .get()/select_for_update(),
        # nunca recien creada en memoria).
        self.factura.refresh_from_db()

    def test_crea_requisicion_y_orden_aprobadas_vinculadas(self):
        orden = OrdenCompraBusinessService.crear_requisicion_y_orden_desde_factura_compra(
            self.factura, self.perfil
        )
        orden.refresh_from_db()

        self.assertEqual(orden.estado, "APROBADA")
        self.assertEqual(orden.factura_asociada_id, self.factura.id)
        self.assertEqual(orden.total, Decimal("119000.00"))
        self.assertEqual(orden.proveedor.numero_documento, "900555111")
        self.assertEqual(orden.items.count(), 1)

        requisicion = orden.requisiciones_vinculadas.get().requisicion
        # G4-02: todos los items nacen ordenados -> ATENDIDA, no "lista para ordenar".
        self.assertEqual(requisicion.estado, RequisicionCompra.Estado.ATENDIDA)
        self.assertIsNone(requisicion.cliente)
        self.assertIsNone(requisicion.plantilla)
        self.assertEqual(requisicion.items.count(), 1)
        item = requisicion.items.get()
        self.assertEqual(item.cantidad_pendiente, Decimal("0.00"))

        self.assertEqual(requisicion.facturas_vinculadas.get().factura_id, self.factura.id)

    def test_reutiliza_proveedor_existente_por_nit(self):
        from apps.proveedores.models import Proveedor

        Proveedor.objects.create(
            razon_social="Proveedor Migracion SAS",
            numero_documento="900555111",
            tipo_documento="NIT",
        )
        orden = OrdenCompraBusinessService.crear_requisicion_y_orden_desde_factura_compra(
            self.factura, self.perfil
        )
        self.assertEqual(Proveedor.objects.filter(numero_documento="900555111").count(), 1)
        self.assertEqual(orden.proveedor.numero_documento, "900555111")

    def test_factura_sin_items_lanza_value_error(self):
        self.factura.items.all().delete()
        with self.assertRaises(ValueError):
            OrdenCompraBusinessService.crear_requisicion_y_orden_desde_factura_compra(
                self.factura, self.perfil
            )

    def test_factura_ya_vinculada_lanza_value_error(self):
        OrdenCompraBusinessService.crear_requisicion_y_orden_desde_factura_compra(
            self.factura, self.perfil
        )
        self.factura.refresh_from_db()
        with self.assertRaises(ValueError):
            OrdenCompraBusinessService.crear_requisicion_y_orden_desde_factura_compra(
                self.factura, self.perfil
            )


class MigrarFacturasAComprasCommandTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        self.sede = Sede.objects.create(nombre="Sede Migracion Compras Comando")
        self.factura = Factura.objects.create(
            numero="MIGCOM-TEST-2",
            prefijo="MIGCOM",
            consecutivo=2,
            tipo=Factura.TipoFactura.FE,
            naturaleza=Factura.Naturaleza.COMPRA,
            estado=Factura.Estado.ACEPTADA,
            fecha_emision="2026-06-02T10:00:00Z",
            emisor_nit="900555222",
            emisor_razon_social="Proveedor Migracion Comando SAS",
            receptor_nit=self.empresa.nit,
            receptor_razon_social=self.empresa.razon_social,
            moneda="COP",
            subtotal=Decimal("200000.00"),
            impuestos=Decimal("38000.00"),
            total=Decimal("238000.00"),
            cufe="fake-cufe-migcom-test-2",
        )
        ItemFactura.objects.create(
            factura=self.factura,
            descripcion="Insumo de prueba 2",
            cantidad=Decimal("1.00"),
            valor_unitario=Decimal("200000.00"),
            porcentaje_iva=Decimal("19.00"),
            valor_iva=Decimal("38000.00"),
            subtotal=Decimal("200000.00"),
            total=Decimal("238000.00"),
        )
        self.factura.refresh_from_db()

    def _run(self, apply=False):
        out = StringIO()
        call_command("migrar_facturas_a_compras", apply=apply, stdout=out)
        return out.getvalue()

    def test_dry_run_no_escribe_nada(self):
        salida = self._run(apply=False)
        self.assertIn("DRY RUN", salida)
        self.assertIn("ordenes_creadas: 1", salida)
        self.assertEqual(OrdenCompra.objects.count(), 0)

    def test_apply_crea_orden_y_es_idempotente(self):
        salida = self._run(apply=True)
        self.assertIn("ordenes_creadas: 1", salida)
        self.assertEqual(OrdenCompra.objects.count(), 1)

        segunda = self._run(apply=True)
        self.assertIn("ya_vinculadas: 1", segunda)
        self.assertIn("ordenes_creadas: 0", segunda)
        self.assertEqual(OrdenCompra.objects.count(), 1)
