"""
Integracion Proyecto <-> Ordenes de Compra (PLAN_INTEGRACION_PROYECTOS_ORDENES_
COMPRA_VENTA_OPCIONAL). Hasta el paso 6 (compras) los endpoints de proyectos
respondian 400 `compras_no_disponible`; con compras instalada delegan en
OrdenCompraSelector y ProjectOrderAssignmentService.
"""

import datetime
from decimal import Decimal

from apps.compras.models import OrdenCompra
from apps.empresa.models import Sede
from apps.proveedores.models import Proveedor
from apps.proyectos.models import Proyecto
from tests.base import SintelTestCase


class ProyectoOrdenesCompraTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        self.sede = Sede.objects.create(nombre="Sede OC Proyecto")
        self.proveedor = Proveedor.objects.create(
            razon_social="Proveedor OC Proyecto",
            numero_documento="900333111",
            tipo_documento="NIT",
        )
        self.proyecto = Proyecto.objects.create(nombre="Proyecto con OC")

    def _orden(self, estado="APROBADA", consecutivo=1):
        return OrdenCompra.objects.create(
            sede=self.sede,
            proveedor=self.proveedor,
            consecutivo=consecutivo,
            numero_documento=f"OC-PRJ-{consecutivo}",
            fecha=datetime.date.today(),
            estado=estado,
            subtotal=Decimal("100000.00"),
            total=Decimal("119000.00"),
            impuestos=Decimal("19000.00"),
        )

    def _url(self, sufijo=""):
        return f"/api/v1/proyectos/{self.proyecto.uuid}/ordenes-compra/{sufijo}"

    def test_disponibles_lista_solo_aprobadas_sin_proyecto(self):
        aprobada = self._orden()
        self._orden(estado="BORRADOR", consecutivo=2)

        resp = self.api_client.get(self._url("disponibles/"))

        self.assertEqual(resp.status_code, 200, resp.content)
        uuids = [o["uuid"] for o in resp.json()["ordenes"]]
        self.assertEqual(uuids, [str(aprobada.uuid)])

    def test_asociar_orden_y_resumen(self):
        orden = self._orden()

        resp = self.api_client.post(
            self._url("asociar/"), {"orden_compra_uuid": str(orden.uuid)}, format="json"
        )

        self.assertEqual(resp.status_code, 200, resp.content)
        orden.refresh_from_db()
        self.assertEqual(orden.proyecto_id, self.proyecto.id)
        self.assertEqual(resp.json()["resumen"]["cantidad_ordenes"], 1)

        resp = self.api_client.get(self._url())
        self.assertEqual(resp.status_code, 200, resp.content)
        body = resp.json()
        self.assertEqual(body["cantidad_ordenes"], 1)
        self.assertEqual(body["comprometido"], "119000.00")
        self.assertEqual(body["ordenes"][0]["uuid"], str(orden.uuid))

    def test_asociar_orden_no_aprobada_es_rechazado(self):
        orden = self._orden(estado="BORRADOR")

        resp = self.api_client.post(
            self._url("asociar/"), {"orden_compra_uuid": str(orden.uuid)}, format="json"
        )

        self.assertEqual(resp.status_code, 422, resp.content)
        self.assertEqual(resp.json()["error"], "estado_invalido")
