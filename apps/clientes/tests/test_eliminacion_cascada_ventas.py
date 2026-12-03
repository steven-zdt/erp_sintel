"""
Eliminacion en cascada de facturas, ventas, cartera y clientes (decisiones del usuario 2026-11-30): borrar la
factura borra venta, cartera y pagos; borrar el cliente conserva facturas y requisiciones; borrar un cobro o
la cartera devuelve el saldo; el movimiento del banco se conserva y queda pendiente.
"""

from datetime import date
from decimal import Decimal

from apps.bancos.models import (
    CuentaBancaria,
    ExtractoBancario,
    MovimientoBancarioAplicacion,
    TransaccionBancaria,
)
from apps.clientes.models import Cartera, CarteraNota, Cliente, PagoCliente
from apps.clientes.services.pagos_cartera_service import PagoCarteraService
from apps.core.eliminacion import eliminar_en_cascada, vista_previa
from apps.facturas.models import (
    Factura,
    MailIngestionCandidate,
    MailIngestionRun,
    NotaCredito,
)
from apps.inventario.models import MovimientoInventario, Producto
from apps.inventario.services.business_service import KardexService
from apps.proveedores.models import CuentasPagar, Proveedor
from apps.ventas.models import ItemVenta, Venta
from tests.base import SintelTestCase


class EliminacionCascadaVentasTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        self.cliente = Cliente.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento="900555444",
            razon_social="Cliente Cascada SAS",
            regimen_tributario="ORDINARIO",
        )
        self.factura = self._factura("CAS-1", cufe="cufe-cascada")
        self.cartera = Cartera.objects.create(
            cliente=self.cliente,
            numero_factura=self.factura.numero,
            factura_uuid=self.factura.uuid,
            fecha_emision=date(2026, 6, 1),
            fecha_vencimiento=date(2026, 7, 1),
            valor_total=Decimal("1000"),
        )

    def _factura(self, numero, naturaleza="VENTA", **extra):
        return Factura.objects.create(
            numero=numero,
            consecutivo=1,
            naturaleza=naturaleza,
            estado=Factura.Estado.ACEPTADA,
            fecha_emision="2026-06-01T00:00:00Z",
            emisor_nit=self.empresa.nit,
            emisor_razon_social=self.empresa.razon_social,
            receptor_nit=self.cliente.numero_documento,
            receptor_razon_social=self.cliente.razon_social,
            cliente_uuid=self.cliente.uuid,
            subtotal=Decimal("1000"),
            total=Decimal("1000"),
            **extra,
        )

    def _venta(self):
        producto = Producto.objects.create(codigo="CAS-P", nombre="Cable cascada")
        KardexService.registrar_movimiento(
            producto_id=producto.id,
            tipo=MovimientoInventario.TipoMovimiento.ENTRADA_AJUSTE,
            cantidad=Decimal("10"),
        )
        venta = Venta.objects.create(
            cliente=self.cliente,
            fecha_emision=date(2026, 6, 1),
            factura_asociada=self.factura,
            estado=Venta.Estado.FACTURADA_DIAN,
        )
        item = ItemVenta.objects.create(
            venta=venta,
            producto=producto,
            descripcion="Cable",
            cantidad=Decimal("4"),
            precio_unitario=Decimal("250"),
        )
        KardexService.registrar_movimiento(
            producto_id=producto.id,
            tipo=MovimientoInventario.TipoMovimiento.SALIDA_VENTA,
            cantidad=Decimal("4"),
            documento_origen_app="ventas",
            documento_origen_modelo="ItemVenta",
            documento_origen_id=item.id,
        )
        return venta, producto

    def _cobro(self, valor="400", origen="MANUAL"):
        return PagoCarteraService.registrar_pago(
            aplicaciones=[{"cartera_uuid": str(self.cartera.uuid), "valor": valor}],
            fecha=date(2026, 6, 10),
            origen=origen,
        )[0]

    def _aplicacion(self, valor="400"):
        cuenta = CuentaBancaria.objects.create(
            nombre="Cuenta cascada", banco="Banco", tipo="AHORROS", numero="CAS-1"
        )
        extracto = ExtractoBancario.objects.create(
            cuenta=cuenta, mes=6, anio=2026, saldo_inicial=0, saldo_final=0
        )
        movimiento = TransaccionBancaria.objects.create(
            extracto=extracto,
            fecha=date(2026, 6, 10),
            descripcion="Abono",
            valor=Decimal(valor),
            saldo=Decimal(valor),
            conciliado=True,
        )
        MovimientoBancarioAplicacion.objects.create(
            transaccion=movimiento,
            tipo_referencia="FACTURA_VENTA",
            referencia_uuid=self.factura.uuid,
            monto_aplicado=Decimal(valor),
            fecha_aplicacion=date(2026, 6, 10),
        )
        return movimiento

    def _saldos(self):
        self.factura.refresh_from_db()
        self.cartera.refresh_from_db()
        return self.factura.valor_pagado, self.cartera.valor_pagado

    def test_la_factura_se_borra_con_venta_cartera_pagos_y_banco_pendiente(self):
        venta, producto = self._venta()
        self._cobro()
        movimiento = self._aplicacion()
        corrida = MailIngestionRun.objects.create()
        candidato = MailIngestionCandidate.objects.create(
            run=corrida,
            sha256="a" * 64,
            cufe="cufe-cascada",
            status="IMPORTED",
            factura=self.factura,
        )

        previa = vista_previa(self.factura)
        cantidades = {r["modelo"]: r["cantidad"] for r in previa["registros"]}
        for modelo in (
            "facturas.Factura",
            "ventas.Venta",
            "clientes.Cartera",
            "clientes.PagoCliente",
            "bancos.MovimientoBancarioAplicacion",
        ):
            self.assertEqual(cantidades.get(modelo), 1, (modelo, cantidades))
        self.assertTrue(Venta.objects.filter(pk=venta.pk).exists())

        eliminar_en_cascada(self.factura)

        self.assertFalse(Factura.objects.filter(pk=self.factura.pk).exists())
        self.assertFalse(Venta.objects.exists())
        self.assertFalse(Cartera.objects.exists())
        self.assertFalse(PagoCliente.objects.exists())
        producto.refresh_from_db()
        self.assertEqual(producto.stock_actual, Decimal("10"))
        movimiento.refresh_from_db()
        self.assertFalse(movimiento.conciliado)
        candidato.refresh_from_db()
        self.assertEqual((candidato.status, candidato.factura_id), ("READY", None))

    def test_la_factura_de_compra_borra_su_obligacion(self):
        compra = self._factura("CAS-C", naturaleza="COMPRA")
        proveedor = Proveedor.objects.create(
            razon_social="Proveedor cascada", tipo_documento="NIT", numero_documento="900123987"
        )
        CuentasPagar.objects.create(
            proveedor=proveedor,
            numero_factura="CAS-C",
            factura_uuid=compra.uuid,
            fecha_emision="2026-06-01",
            fecha_vencimiento="2026-07-01",
            valor_total=Decimal("1000"),
        )

        eliminar_en_cascada(compra)

        self.assertFalse(CuentasPagar.objects.exists())
        self.assertTrue(Proveedor.objects.filter(pk=proveedor.pk).exists())

    def test_el_cliente_se_borra_y_sus_facturas_quedan(self):
        self._venta()
        self._cobro()

        resumen = eliminar_en_cascada(self.cliente)

        self.assertFalse(Cliente.objects.filter(pk=self.cliente.pk).exists())
        self.assertFalse(Venta.objects.exists())
        self.assertFalse(Cartera.objects.exists())
        self.factura.refresh_from_db()
        self.assertIsNone(self.factura.cliente_uuid)
        self.assertEqual(self.factura.valor_pagado, Decimal("0"))
        self.assertTrue(any("Se conservan 1 factura" in a for a in resumen["avisos"]), resumen)
        self.assertFalse(any("vuelve a crear" in a for a in resumen["avisos"]), resumen)

    def test_borrar_un_cobro_devuelve_el_saldo(self):
        primero = self._cobro("400")
        self._cobro("100")
        self.assertEqual(self._saldos(), (Decimal("500"), Decimal("500")))

        eliminar_en_cascada(primero)

        self.assertEqual(self._saldos(), (Decimal("100"), Decimal("100")))

    def test_un_cobro_reversado_se_borra_con_su_reverso(self):
        pago = self._cobro("400")
        self._cobro("100")
        reverso = PagoCarteraService.reversar_pago(pago_uuid=pago.uuid, motivo="error")
        self.assertEqual(self._saldos(), (Decimal("100"), Decimal("100")))

        eliminar_en_cascada(reverso)

        self.assertEqual(PagoCliente.objects.count(), 1)
        self.assertEqual(self._saldos(), (Decimal("100"), Decimal("100")))

    def test_borrar_un_cobro_de_bancos_quita_su_aplicacion(self):
        pago = self._cobro("400", origen="BANCOS")
        movimiento = self._aplicacion("400")

        eliminar_en_cascada(pago)

        self.assertFalse(MovimientoBancarioAplicacion.objects.exists())
        movimiento.refresh_from_db()
        self.assertFalse(movimiento.conciliado)
        self.assertEqual(self._saldos(), (Decimal("0"), Decimal("0")))

    def test_borrar_la_cartera_deja_la_factura_sin_pagos(self):
        self._cobro()
        self._aplicacion()
        CarteraNota.objects.create(cartera=self.cartera, texto="seguimiento")

        resumen = eliminar_en_cascada(self.cartera)

        self.factura.refresh_from_db()
        self.assertEqual(
            (self.factura.valor_pagado, self.factura.estado_pago), (Decimal("0"), "NO_PAGADA")
        )
        self.assertFalse(MovimientoBancarioAplicacion.objects.exists())
        self.assertFalse(CarteraNota.objects.exists())
        self.assertTrue(any("vuelve a crear" in a for a in resumen["avisos"]), resumen)

    def test_borrar_la_nota_credito_revive_la_factura(self):
        Factura.objects.filter(pk=self.factura.pk).update(estado=Factura.Estado.ANULADA)
        nota = NotaCredito.objects.create(
            factura=self.factura, numero="NC-CAS", cude="cude-cas", total=Decimal("1000")
        )

        eliminar_en_cascada(nota)

        self.factura.refresh_from_db()
        self.assertEqual(self.factura.estado, Factura.Estado.ACEPTADA)

    def test_api_solo_admin(self):
        pago = self._cobro()
        nota = CarteraNota.objects.create(cartera=self.cartera, texto="seguimiento")
        venta, _producto = self._venta()
        urls = [
            f"/api/v1/clientes/pagos/{pago.uuid}/",
            f"/api/v1/clientes/cartera-notas/{nota.uuid}/",
            f"/api/v1/ventas/{venta.uuid}/",
            f"/api/v1/clientes/cartera/{self.cartera.uuid}/",
            f"/api/v1/facturas/{self.factura.uuid}/",
            f"/api/v1/clientes/{self.cliente.uuid}/",
        ]
        type(self.user).objects.filter(pk=self.user.pk).update(rol="OPERADOR")
        self.user.refresh_from_db()
        self.api_client.force_authenticate(self.user)
        for url in urls:
            self.assertEqual(self.api_client.delete(url).status_code, 403, url)
            self.assertEqual(
                self.api_client.get(url + "vista-previa-eliminacion/").status_code, 403, url
            )
        type(self.user).objects.filter(pk=self.user.pk).update(rol="ADMIN")
        self.user.refresh_from_db()
        self.api_client.force_authenticate(self.user)
        for url in urls:
            previa = self.api_client.get(url + "vista-previa-eliminacion/")
            self.assertEqual(previa.status_code, 200, (url, previa.content))
            resp = self.api_client.delete(url)
            self.assertEqual(resp.status_code, 200, (url, resp.content))
