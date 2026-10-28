"""
Una Orden de Compra puede consolidar varias Requisiciones (y una Requisicion repartirse en
varias Ordenes): cada requisicion consume solo lo que sus lineas aportan a la orden, y su
cantidad ordenada y su estado siguen a las ordenes activas.
"""

from datetime import date
from decimal import Decimal

from apps.compras.models import OrdenCompra, OrdenCompraRequisicion, PlantillaOrdenCompra
from apps.compras.requisiciones.services.business_service import (
    RequisicionCompraBusinessService,
)
from apps.compras.services.business_service import OrdenCompraBusinessService
from apps.compras.tests.factories import datos_numeracion_requisicion
from apps.cotizaciones.models import Cotizacion
from apps.empresa.models import Sede
from apps.perfil.models import Perfil
from apps.proveedores.models import Proveedor
from tests.base import SintelTestCase


class OrdenVariasRequisicionesTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        self.sede = Sede.objects.create(nombre="Sede Multi Req")
        self.solicitante = Perfil.objects.get_or_create(
            user=self.user, defaults={"cargo": "Comprador"}
        )[0]
        self.proveedor = Proveedor.objects.create(
            razon_social="Proveedor Multi Req",
            tipo_documento="NIT",
            numero_documento="900800700",
            activo=True,
        )
        self.plantilla = PlantillaOrdenCompra.objects.create(
            nombre="Plantilla Multi Req",
            prefijo="MULTIOC",
            rango_desde=1,
            rango_hasta=1000,
            consecutivo_actual=1,
            vigente=True,
        )
        self.n_cotizaciones = 0

    def _requisicion(self, valor_unitario, cantidad="10"):
        self.n_cotizaciones += 1
        cotizacion = Cotizacion.objects.create(
            numero_cotizacion=f"COT-MULTI-REQ-{self.n_cotizaciones}",
            fecha_vencimiento=date.today(),
        )
        ok, req, _ = RequisicionCompraBusinessService.crear_requisicion(
            {
                "fecha_necesidad": date.today(),
                "tipo": "BIEN",
                "prioridad": "MEDIA",
                "justificacion": "Multi",
                "observaciones": "",
                "proyecto": None,
                "responsable_aprobacion": None,
                "cotizaciones": [cotizacion],
                **datos_numeracion_requisicion(),
            },
            [
                {
                    "tipo_item": "BIEN",
                    "descripcion": "Item",
                    "cantidad_solicitada": cantidad,
                    "valor_unitario_estimado": valor_unitario,
                    "porcentaje_iva": "0",
                    "unidad_medida": "UND",
                }
            ],
            self.sede,
            self.solicitante,
        )
        self.assertTrue(ok, req)
        RequisicionCompraBusinessService.enviar_a_aprobacion(str(req.uuid))
        ok, req, _ = RequisicionCompraBusinessService.aprobar_requisicion(str(req.uuid))
        self.assertTrue(ok, req)
        return req

    def _orden(self, requisiciones, lineas):
        """lineas: [(requisicion, cantidad, valor_unitario)]"""
        items = [
            {
                "descripcion": "Item",
                "cantidad": cantidad,
                "valor_unitario": valor,
                "porcentaje_iva": "0",
                "requisicion_item_uuid": req.items.first().uuid,
            }
            for req, cantidad, valor in lineas
        ]
        data = {
            "plantilla": str(self.plantilla.uuid),
            "proveedor": str(self.proveedor.uuid),
            "fecha": date.today(),
            "requisiciones": [str(r.uuid) for r in requisiciones],
        }
        return OrdenCompraBusinessService.crear_orden_compra(data, items, self.sede)

    def _monto(self, orden, req):
        return OrdenCompraRequisicion.objects.get(
            orden_compra=orden, requisicion=req
        ).monto_asignado

    def test_cada_requisicion_consume_lo_que_aportan_sus_lineas(self):
        a = self._requisicion("1000")
        b = self._requisicion("2000")
        ok, orden, code = self._orden([a, b], [(a, "4", "1000"), (b, "5", "2000")])
        self.assertTrue(ok, orden)
        self.assertEqual(code, 201)
        self.assertEqual(self._monto(orden, a), Decimal("4000.00"))
        self.assertEqual(self._monto(orden, b), Decimal("10000.00"))
        for req in (a, b):
            req.refresh_from_db()
            self.assertEqual(req.estado, "PARCIALMENTE_ATENDIDA")
        self.assertEqual(a.items.first().cantidad_ordenada, Decimal("4"))
        self.assertEqual(b.items.first().cantidad_ordenada, Decimal("5"))

    def test_una_requisicion_se_reparte_en_varias_ordenes_hasta_atenderse(self):
        a = self._requisicion("1000")
        ok, _, _ = self._orden([a], [(a, "4", "1000")])
        self.assertTrue(ok)
        ok, segunda, _ = self._orden([a], [(a, "6", "1000")])
        self.assertTrue(ok, segunda)
        a.refresh_from_db()
        self.assertEqual(a.estado, "ATENDIDA")
        self.assertEqual(a.items.first().cantidad_ordenada, Decimal("10"))

    def test_no_se_ordena_mas_de_lo_pendiente(self):
        a = self._requisicion("1000")
        self.assertTrue(self._orden([a], [(a, "4", "1000")])[0])
        ok, result, _ = self._orden([a], [(a, "7", "1000")])
        self.assertFalse(ok)
        self.assertEqual(OrdenCompra.objects.count(), 1)
        a.refresh_from_db()
        self.assertEqual(a.items.first().cantidad_ordenada, Decimal("4"))

    def test_linea_de_requisicion_ajena_a_la_orden_es_rechazada(self):
        a = self._requisicion("1000")
        b = self._requisicion("2000")
        ok, result, _ = self._orden([a], [(b, "1", "2000")])
        self.assertFalse(ok)
        self.assertEqual(OrdenCompra.objects.count(), 0)

    def test_anular_la_orden_libera_las_requisiciones(self):
        a = self._requisicion("1000")
        b = self._requisicion("2000")
        ok, orden, _ = self._orden([a, b], [(a, "10", "1000"), (b, "10", "2000")])
        self.assertTrue(ok, orden)
        a.refresh_from_db()
        self.assertEqual(a.estado, "ATENDIDA")

        ok, _, _ = OrdenCompraBusinessService.cambiar_estado_orden_compra(
            str(orden.uuid), "ANULADA"
        )
        self.assertTrue(ok)
        for req in (a, b):
            req.refresh_from_db()
            self.assertEqual(req.estado, "APROBADA")
            self.assertEqual(req.items.first().cantidad_ordenada, Decimal("0"))
        # y se puede volver a ordenar todo
        self.assertTrue(self._orden([a], [(a, "10", "1000")])[0])

    def test_editar_la_cantidad_de_una_linea_reasigna_el_monto(self):
        a = self._requisicion("1000")
        b = self._requisicion("2000")
        ok, orden, _ = self._orden([a, b], [(a, "4", "1000"), (b, "5", "2000")])
        self.assertTrue(ok, orden)
        item_a = orden.items.get(requisicion_item_uuid=a.items.first().uuid)
        item_b = orden.items.get(requisicion_item_uuid=b.items.first().uuid)
        ok, orden, _ = OrdenCompraBusinessService.actualizar_orden_compra(
            str(orden.uuid),
            {},
            [
                {
                    "uuid": str(item_a.uuid),
                    "descripcion": "Item",
                    "cantidad": "2",
                    "valor_unitario": "1000",
                    "porcentaje_iva": "0",
                },
                {
                    "uuid": str(item_b.uuid),
                    "descripcion": "Item",
                    "cantidad": "5",
                    "valor_unitario": "2000",
                    "porcentaje_iva": "0",
                },
            ],
        )
        self.assertTrue(ok, orden)
        self.assertEqual(self._monto(orden, a), Decimal("2000.00"))
        self.assertEqual(a.items.first().cantidad_ordenada, Decimal("2"))

    def test_eliminar_la_orden_libera_la_requisicion(self):
        a = self._requisicion("1000")
        ok, orden, _ = self._orden([a], [(a, "10", "1000")])
        self.assertTrue(ok, orden)
        ok, _, _ = OrdenCompraBusinessService.eliminar_orden_compra(str(orden.uuid))
        self.assertTrue(ok)
        a.refresh_from_db()
        self.assertEqual(a.estado, "APROBADA")
        self.assertEqual(a.items.first().cantidad_ordenada, Decimal("0"))

    def test_listado_muestra_las_requisiciones_de_origen(self):
        from apps.compras.api.serializers import OrdenCompraListSerializer
        from apps.compras.services.selectors import OrdenCompraSelector

        a = self._requisicion("1000")
        b = self._requisicion("2000")
        ok, orden, _ = self._orden([a, b], [(a, "4", "1000"), (b, "5", "2000")])
        self.assertTrue(ok, orden)
        fila = OrdenCompraListSerializer(OrdenCompraSelector.get_list(), many=True).data[0]
        esperado = {a.numero_documento, b.numero_documento}
        self.assertEqual(set(fila["requisiciones_origen"].split(", ")), esperado)
