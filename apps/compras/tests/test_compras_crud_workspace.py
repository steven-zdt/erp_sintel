"""
Test funcional completo de CRUD de Ordenes de Compra en el workspace
(Capa 2: via API real, mismo endpoint que el offcanvas/JS del frontend
consume). Contraparte de clientes/proveedores -- hueco real detectado
durante la mision UI/UX: Compras tenia tests especificos (F5 scope,
recepcion, sincronizacion CxP) pero ninguno de ciclo de vida basico
CREATE->READ->UPDATE->cambiar-estado->DELETE con caminos negativos
(Fase 8 de la mision).

Verifica:
- LIST: GET /api/v1/compras/
- CREATE: POST /api/v1/compras/ (con items, plantilla, proveedor)
- READ: GET /api/v1/compras/{uuid}/
- UPDATE: PATCH /api/v1/compras/{uuid}/
- Cambio de estado: POST /api/v1/compras/{uuid}/cambiar-estado/
- DELETE: DELETE /api/v1/compras/{uuid}/ (regla real: solo BORRADOR)
- Negativos: items vacios, fecha_entrega < fecha, transicion invalida,
  eliminar orden ya aprobada, UUID inexistente
"""

from datetime import date, timedelta

from django.utils import timezone
from rest_framework import status

from apps.compras.models import OrdenCompra, PlantillaOrdenCompra
from apps.compras.requisiciones.services.business_service import (
    RequisicionCompraBusinessService,
)
from apps.compras.tests.factories import datos_numeracion_requisicion
from apps.cotizaciones.models import Cotizacion
from apps.empresa.models import Sede
from apps.facturas.models import Factura
from apps.perfil.models import Perfil
from apps.proveedores.models import Proveedor
from tests.base import SintelTestCase


class ComprasCrudWorkspaceTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        # IsTenantAdminOrReadOnly lee Perfil.rol (SSoT v2.61.8), no
        # TenantMembership.rol -- SintelTenantTestCase solo crea el segundo.
        self.perfil = Perfil.objects.get_or_create(
            user=self.user,
            defaults={"cargo": "Gerente de Compras"},
        )[0]
        self.sede = Sede.objects.create(nombre="Sede CRUD Test")
        self.proveedor = Proveedor.objects.create(
            razon_social="Proveedor CRUD Test",
            tipo_documento="NIT",
            numero_documento="900555222",
            activo=True,
        )
        self.plantilla = PlantillaOrdenCompra.objects.create(
            nombre="Plantilla CRUD Test",
            prefijo="OCCRUD",
            rango_desde=1,
            rango_hasta=1000,
            consecutivo_actual=1,
            vigente=True,
        )
        self.requisicion = self._crear_requisicion_aprobada()

    def _crear_requisicion_aprobada(self):
        """Toda OrdenCompra ahora requiere >= 1 Requisicion, sin excepcion
        posible (PLAN_CENTRO_APROBACIONES_DASHBOARD_COMPRAS.md #3) -- este
        archivo no es especifico de Requisiciones, pero ya no existe una via
        de excepcion para evitar fabricar esta cadena."""
        cotizacion = Cotizacion.objects.create(
            numero_cotizacion="COT-CRUD-TEST",
            fecha_vencimiento=date.today() + timedelta(days=30),
        )
        ok, req, code = RequisicionCompraBusinessService.crear_requisicion(
            {
                "fecha_necesidad": date.today() + timedelta(days=5),
                "tipo": "BIEN",
                "prioridad": "MEDIA",
                "justificacion": "Requisicion de soporte para test de CRUD generico",
                "observaciones": "",
                "proyecto": None,
                "responsable_aprobacion": None,
                "cotizaciones": [cotizacion],
                **datos_numeracion_requisicion(),
            },
            [
                {
                    "tipo_item": "BIEN",
                    "descripcion": "Item CRUD",
                    "cantidad_solicitada": "10",
                    "valor_unitario_estimado": "100000",
                    "porcentaje_iva": "19",
                    "unidad_medida": "UND",
                }
            ],
            self.sede,
            self.perfil,
        )
        assert ok, req
        RequisicionCompraBusinessService.enviar_a_aprobacion(str(req.uuid))
        ok, req, code = RequisicionCompraBusinessService.aprobar_requisicion(str(req.uuid))
        assert ok, req
        return req

    def _payload_valido(self):
        return {
            "plantilla": str(self.plantilla.uuid),
            "proveedor": str(self.proveedor.uuid),
            "sede": str(self.sede.uuid),
            "fecha": "2026-06-01",
            "fecha_entrega": "2026-06-10",
            "observaciones": "Orden de prueba CRUD",
            "requisiciones": [str(self.requisicion.uuid)],
            "items": [
                {
                    "descripcion": "Item de prueba",
                    "cantidad": "2",
                    "valor_unitario": "100000",
                    "porcentaje_iva": "19",
                }
            ],
        }

    def _crear_borrador(self):
        """Orden en BORRADOR creada por el servicio. Por la API, lo que crea un ADMIN queda APROBADA solo y lo que
        crea un OPERADOR pasa a aprobacion (politica 2026-10-24): editar y eliminar solo aplican a un borrador real."""
        from apps.compras.services.business_service import OrdenCompraBusinessService

        payload = self._payload_valido()
        items = payload.pop("items")
        payload.pop("sede")
        ok, orden, _ = OrdenCompraBusinessService.crear_orden_compra(payload, items, self.sede)
        self.assertTrue(ok, orden)
        return str(orden.uuid)

    def test_orden_compra_crud_completo(self):
        # 1. LIST inicial
        resp = self.api_client.get("/api/v1/compras/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.content)
        initial_count = len(resp.json().get("results", resp.json()))

        # 2. CREATE por la API: lo que crea un ADMIN queda APROBADA solo (politica de aprobacion 2026-10-24)
        resp = self.api_client.post("/api/v1/compras/", data=self._payload_valido(), format="json")
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.content)
        created = resp.json()
        self.assertEqual(created["estado"], "APROBADA")
        self.assertEqual(len(created["items"]), 1)
        # El resto del CRUD (editar, eliminar) solo aplica a un BORRADOR: se parte de uno real.
        orden_uuid = self._crear_borrador()

        orden_db = OrdenCompra.objects.get(uuid=orden_uuid)
        self.assertEqual(orden_db.observaciones, "Orden de prueba CRUD")

        # 3. READ
        resp = self.api_client.get(f"/api/v1/compras/{orden_uuid}/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.content)
        self.assertEqual(resp.json()["proveedor_nombre"], "Proveedor CRUD Test")

        # 4. UPDATE (partial)
        resp = self.api_client.patch(
            f"/api/v1/compras/{orden_uuid}/",
            data={"observaciones": "Orden actualizada CRUD"},
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.content)
        self.assertEqual(resp.json()["observaciones"], "Orden actualizada CRUD")

        # 5. LIST refleja las dos ordenes (la autoaprobada por la API y el borrador del servicio)
        resp = self.api_client.get("/api/v1/compras/")
        items = resp.json().get("results", resp.json())
        self.assertEqual(len(items), initial_count + 2)

        # 6. DELETE negativo: transicion invalida antes de cambiar estado
        resp = self.api_client.post(
            f"/api/v1/compras/{orden_uuid}/cambiar-estado/",
            data={"estado": "RECIBIDA"},
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST, resp.content)

        # 7a. APROBADA ya no se alcanza por esta via (CORRECCION 2026-10-06:
        # solo desde el Centro de Aprobaciones) -- el test heredado del CRM
        # esperaba 200 aqui.
        resp = self.api_client.post(
            f"/api/v1/compras/{orden_uuid}/cambiar-estado/",
            data={"estado": "APROBADA"},
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN, resp.content)
        self.assertEqual(resp.json()["error"], "requiere_centro_aprobaciones")

        # 7b. Cambiar estado valido: BORRADOR -> ANULADA
        resp = self.api_client.post(
            f"/api/v1/compras/{orden_uuid}/cambiar-estado/",
            data={"estado": "ANULADA"},
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.content)
        self.assertEqual(resp.json()["estado"], "ANULADA")

        # 8. DELETE negativo: ya no esta en Borrador, no se puede eliminar
        resp = self.api_client.delete(f"/api/v1/compras/{orden_uuid}/")
        self.assertIn(
            resp.status_code, (status.HTTP_400_BAD_REQUEST, status.HTTP_409_CONFLICT), resp.content
        )
        self.assertTrue(OrdenCompra.objects.filter(uuid=orden_uuid).exists())

    def test_orden_compra_delete_positivo_en_borrador(self):
        """Queda ANULADA con su numero y suelta su factura (decision del usuario 2026-11-30)."""
        orden_uuid = self._crear_borrador()
        orden = OrdenCompra.objects.get(uuid=orden_uuid)
        factura = Factura.objects.create(
            numero="FAC-OC-DEL-1",
            consecutivo=1,
            fecha_emision=timezone.now(),
            emisor_nit="900111222",
            receptor_nit="800222333",
            total=1,
        )
        OrdenCompra.objects.filter(pk=orden.pk).update(factura_asociada=factura)

        resp = self.api_client.delete(f"/api/v1/compras/{orden_uuid}/")
        self.assertEqual(resp.status_code, status.HTTP_204_NO_CONTENT, resp.content)
        anulada = OrdenCompra.objects.get(uuid=orden_uuid)
        self.assertEqual(
            (anulada.estado, anulada.numero_documento, anulada.factura_asociada_id),
            ("ANULADA", orden.numero_documento, None),
        )

    def test_orden_compra_rechazada_no_gasta_consecutivo(self):
        payload = self._payload_valido()
        plantilla = PlantillaOrdenCompra.objects.get(uuid=payload["plantilla"])
        antes = plantilla.consecutivo_actual
        payload["proveedor"] = "00000000-0000-0000-0000-000000000000"
        resp = self.api_client.post("/api/v1/compras/", data=payload, format="json")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST, resp.content)
        plantilla.refresh_from_db()
        self.assertEqual(plantilla.consecutivo_actual, antes)

    def test_orden_compra_create_sin_items_es_rechazada(self):
        payload = self._payload_valido()
        payload["items"] = []
        resp = self.api_client.post("/api/v1/compras/", data=payload, format="json")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST, resp.content)

    def test_orden_compra_create_fecha_entrega_anterior_a_fecha_es_rechazada(self):
        payload = self._payload_valido()
        payload["fecha"] = "2026-06-10"
        payload["fecha_entrega"] = "2026-06-01"
        resp = self.api_client.post("/api/v1/compras/", data=payload, format="json")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST, resp.content)
        self.assertIn("fecha_entrega", resp.json())

    def test_orden_compra_read_uuid_inexistente_retorna_404(self):
        resp = self.api_client.get("/api/v1/compras/00000000-0000-0000-0000-000000000000/")
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND, resp.content)
