"""
Eliminacion en cascada en Compras (decisiones del usuario 2026-11-30): la orden se borra con sus recepciones,
entradas de inventario, obligacion y pagos; la recepcion devuelve lo recibido; la existencia puede quedar
negativa con aviso; la plantilla se borra sin borrar sus documentos. Solo ADMIN.
"""

from decimal import Decimal

from apps.compras.models import (
    OrdenCompra,
    PlantillaOrdenCompra,
    RecepcionCompra,
    RecepcionCompraItem,
)
from apps.compras.tests.test_f21_recepcion_compra import RecepcionCompraF21TestsBase
from apps.core.eliminacion import eliminar_en_cascada, vista_previa
from apps.inventario.models import MovimientoInventario
from apps.proveedores.models import CuentasPagar, PagoProveedor
from apps.proveedores.services.business_service import CuentasPagarBusinessService


class EliminacionCascadaComprasTests(RecepcionCompraF21TestsBase):
    def _obligacion(self):
        cuenta = CuentasPagar.objects.create(
            proveedor=self.proveedor,
            numero_factura="F21-OC-1",
            fecha_emision="2026-06-01",
            fecha_vencimiento="2026-07-01",
            valor_total=Decimal("1000"),
            orden_compra_uuid=self.orden.uuid,
        )
        CuentasPagarBusinessService.registrar_abono(str(cuenta.uuid), Decimal("400"), "abono")
        return cuenta

    def _existencia(self):
        self.producto.refresh_from_db()
        return self.producto.stock_actual

    def test_la_orden_se_borra_con_recepciones_inventario_obligacion_y_pagos(self):
        self._crear_y_confirmar(Decimal("100"))
        cuenta = self._obligacion()
        self.assertTrue(PagoProveedor.objects.filter(cuenta_pagar=cuenta).exists())

        previa = vista_previa(self.orden)
        cantidades = {r["modelo"]: r["cantidad"] for r in previa["registros"]}
        self.assertEqual(cantidades["compras.RecepcionCompra"], 1)
        self.assertEqual(cantidades["inventario.MovimientoInventario"], 1)
        self.assertEqual(cantidades["proveedores.CuentasPagar"], 1)
        self.assertEqual(cantidades["proveedores.PagoProveedor"], 1)
        self.assertTrue(any("pagos registrados" in a for a in previa["avisos"]))
        self.assertEqual(self._existencia(), Decimal("100"))  # la vista previa no borra

        eliminar_en_cascada(self.orden)

        self.assertFalse(OrdenCompra.objects.filter(pk=self.orden.pk).exists())
        self.assertFalse(RecepcionCompra.objects.exists())
        self.assertFalse(MovimientoInventario.objects.exists())
        self.assertFalse(CuentasPagar.objects.filter(pk=cuenta.pk).exists())
        self.assertFalse(PagoProveedor.objects.exists())
        self.assertEqual(self._existencia(), Decimal("0"))

    def test_la_obligacion_de_una_factura_se_conserva_sin_la_orden(self):
        cuenta = self._obligacion()
        CuentasPagar.objects.filter(pk=cuenta.pk).update(
            factura_uuid="11111111-1111-1111-1111-111111111111"
        )

        eliminar_en_cascada(self.orden)

        cuenta.refresh_from_db()
        self.assertIsNone(cuenta.orden_compra_uuid)
        self.assertEqual(cuenta.valor_pagado, Decimal("400"))

    def test_borrar_una_recepcion_devuelve_lo_recibido_a_la_orden(self):
        primera = self._crear_y_confirmar(Decimal("60"))
        segunda = self._crear_y_confirmar(Decimal("40"))

        eliminar_en_cascada(segunda)

        self.item.refresh_from_db()
        self.orden.refresh_from_db()
        self.assertEqual(
            (self.item.cantidad_recibida, self.orden.estado), (Decimal("60"), "PARCIAL")
        )
        self.assertEqual(self._existencia(), Decimal("60"))
        eliminar_en_cascada(primera)
        self.item.refresh_from_db()
        self.orden.refresh_from_db()
        self.assertEqual(
            (self.item.cantidad_recibida, self.orden.estado), (Decimal("0"), "APROBADA")
        )
        self.assertFalse(RecepcionCompraItem.objects.exists())

    def test_existencia_negativa_se_permite_con_aviso(self):
        recepcion = self._crear_y_confirmar(Decimal("100"))
        MovimientoInventario.objects.create(
            producto=self.producto,
            tipo=MovimientoInventario.TipoMovimiento.SALIDA_BAJA,
            cantidad=Decimal("30"),
        )

        resumen = eliminar_en_cascada(recepcion)

        self.assertEqual(self._existencia(), Decimal("-30"))
        self.assertTrue(any("existencia negativa (-30)" in a for a in resumen["avisos"]))

    def test_la_plantilla_se_borra_y_la_orden_queda(self):
        resumen = eliminar_en_cascada(self.plantilla)

        self.orden.refresh_from_db()
        self.assertIsNone(self.orden.plantilla_id)
        self.assertFalse(PlantillaOrdenCompra.objects.filter(pk=self.plantilla.pk).exists())
        self.assertEqual(
            [r["modelo"] for r in resumen["registros"]], ["compras.PlantillaOrdenCompra"]
        )
        self.assertTrue(any("sin este vínculo" in a for a in resumen["avisos"]))

    def test_api_solo_admin(self):
        recepcion = self._crear_y_confirmar(Decimal("10"))
        urls = (
            f"/api/v1/compras/{self.orden.uuid}/",
            f"/api/v1/compras/recepciones/{recepcion.uuid}/",
            f"/api/v1/compras/plantillas/{self.plantilla.uuid}/",
        )
        type(self.user).objects.filter(pk=self.user.pk).update(rol="OPERADOR")
        self.user.refresh_from_db()
        self.api_client.force_authenticate(self.user)
        for url in urls:
            self.assertEqual(self.api_client.delete(url).status_code, 403, url)
            self.assertEqual(
                self.api_client.get(url + "vista-previa-eliminacion/").status_code, 403
            )
        type(self.user).objects.filter(pk=self.user.pk).update(rol="ADMIN")
        self.user.refresh_from_db()
        self.api_client.force_authenticate(self.user)
        for url in (urls[1], urls[0], urls[2]):
            self.assertEqual(
                self.api_client.get(url + "vista-previa-eliminacion/").status_code, 200
            )
            resp = self.api_client.delete(url)
            self.assertEqual(resp.status_code, 200, resp.content)
