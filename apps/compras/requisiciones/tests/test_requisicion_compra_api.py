"""
Fase 12 (autorizada por el usuario 2026-09-25): API REST de
RequisicionCompra -- CRUD completo via APIClient (mismo patron que
apps/compras/tests/test_compras_crud_workspace.py), acciones de
y acciones de maquina de estados.
"""

from datetime import date, timedelta

from rest_framework import status

from apps.compras.requisiciones.models import RequisicionCompra
from apps.compras.tests.factories import datos_numeracion_requisicion, numero_requisicion
from apps.cotizaciones.models import Cotizacion
from apps.empresa.models import Sede
from tests.base import SintelTestCase


class RequisicionCompraApiTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        self.perfil.cargo = "Gerente de Compras"
        self.perfil.save(update_fields=["cargo"])
        self.sede = Sede.objects.create(nombre="Sede Req API")
        # Cotizacion opcional (PLAN_NUEVA_REQUISICION_FORMULARIO #1).
        self.cotizacion = Cotizacion.objects.create(
            numero_cotizacion="COT-REQ-API-001",
            fecha_vencimiento=date.today() + timedelta(days=30),
        )

    def _payload_valido(self, **overrides):
        data = {
            "fecha_solicitud": date.today().isoformat(),
            "fecha_necesidad": (date.today() + timedelta(days=7)).isoformat(),
            "tipo": "BIEN",
            "prioridad": "MEDIA",
            "justificacion": "Necesidad real de prueba API",
            "observaciones": "",
            **datos_numeracion_requisicion(as_uuid=True),
            "items": [
                {
                    "tipo_item": "BIEN",
                    "descripcion": "Item API",
                    "cantidad_solicitada": "2",
                    "valor_unitario_estimado": "75000",
                    "porcentaje_iva": "19",
                }
            ],
        }
        data.update(overrides)
        return data

    def _crear_borrador(self, **overrides):
        """Requisicion en BORRADOR creada por el servicio. Por la API, lo que crea un ADMIN queda APROBADA solo y lo
        que crea un OPERADOR pasa a aprobacion (politica 2026-10-24): los tests de la maquina de estados parten de
        un borrador real."""
        from apps.compras.requisiciones.services.business_service import (
            RequisicionCompraBusinessService,
        )

        payload = self._payload_valido(**overrides)
        items = payload.pop("items")
        payload.pop("plantilla"), payload.pop("cliente")
        ok, req, _ = RequisicionCompraBusinessService.crear_requisicion(
            {**payload, **datos_numeracion_requisicion(), "cotizaciones": [self.cotizacion]},
            items,
            self.sede,
            self.perfil,
        )
        self.assertTrue(ok, req)
        return str(req.uuid)

    def test_usuario_sin_perfil_crea_y_envia_requisicion(self):
        """El Perfil es perezoso: un cliente solo-API sin Perfil recibia 422
        `solicitante_requerido` al crear."""
        from django.contrib.auth import get_user_model
        from rest_framework.test import APIClient

        user = get_user_model().objects.create_user(
            username="req_sin_perfil", email="req_sin_perfil@example.com", password="x", rol="ADMIN"
        )
        client = APIClient()
        client.force_authenticate(user=user)

        resp = client.post(
            "/api/v1/compras/requisiciones/", data=self._payload_valido(), format="json"
        )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.content)
        # Politica de aprobacion (2026-10-24): lo que crea un ADMIN queda APROBADA solo.
        self.assertEqual(resp.data["estado"], "APROBADA")
        self.assertTrue(hasattr(user, "perfil"))

    def test_uuid_invalido_en_url_es_400_no_500(self):
        """ServiceErrorMixin mapea el ValidationError de Django (uuid mal
        formado en `filter(uuid=...)`) a 400; antes caia en el 500 generico."""
        resp = self.api_client.patch(
            "/api/v1/compras/requisiciones/None/", data={"observaciones": "x"}, format="json"
        )
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST, resp.content)

    def test_requisicion_crud_completo(self):
        # LIST inicial
        resp = self.api_client.get("/api/v1/compras/requisiciones/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.content)
        initial_count = len(resp.json().get("results", resp.json()))

        # CREATE
        resp = self.api_client.post(
            "/api/v1/compras/requisiciones/", data=self._payload_valido(), format="json"
        )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.content)
        created = resp.json()
        # Politica de aprobacion (2026-10-24): el ADMIN crea y la requisicion queda APROBADA sola.
        self.assertEqual(created["estado"], "APROBADA")
        self.assertEqual(created["numero_documento"], numero_requisicion(1))
        self.assertEqual(len(created["items"]), 1)
        # El resto del CRUD (editar, eliminar) solo aplica a un BORRADOR: se parte de uno real.
        req_uuid = self._crear_borrador()

        # READ
        resp = self.api_client.get(f"/api/v1/compras/requisiciones/{req_uuid}/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.content)

        # UPDATE (partial, solo BORRADOR)
        resp = self.api_client.patch(
            f"/api/v1/compras/requisiciones/{req_uuid}/",
            data={"observaciones": "Actualizada via API"},
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.content)
        self.assertEqual(resp.json()["observaciones"], "Actualizada via API")

        # LIST refleja las dos (la autoaprobada por la API y el borrador del servicio)
        resp = self.api_client.get("/api/v1/compras/requisiciones/")
        items = resp.json().get("results", resp.json())
        self.assertEqual(len(items), initial_count + 2)

        # estado NO es editable via PATCH generico
        resp = self.api_client.patch(
            f"/api/v1/compras/requisiciones/{req_uuid}/",
            data={"estado": "APROBADA"},
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.content)
        req_db = RequisicionCompra.objects.get(uuid=req_uuid)
        self.assertEqual(req_db.estado, "BORRADOR")  # el intento de PATCH fue ignorado, no aplicado

        # DELETE positivo (BORRADOR sin dependencias): queda CANCELADA con su numero
        numero = req_db.numero_documento
        resp = self.api_client.delete(f"/api/v1/compras/requisiciones/{req_uuid}/")
        self.assertEqual(resp.status_code, status.HTTP_204_NO_CONTENT, resp.content)
        req_db.refresh_from_db()
        self.assertEqual((req_db.estado, req_db.numero_documento), ("CANCELADA", numero))

    def test_requisicion_create_sin_items_es_rechazada(self):
        payload = self._payload_valido()
        payload["items"] = []
        resp = self.api_client.post("/api/v1/compras/requisiciones/", data=payload, format="json")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST, resp.content)

    def test_requisicion_read_uuid_inexistente_retorna_404(self):
        resp = self.api_client.get(
            "/api/v1/compras/requisiciones/00000000-0000-0000-0000-000000000000/"
        )
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND, resp.content)

    def test_flujo_estados_via_api(self):
        req_uuid = self._crear_borrador()

        resp = self.api_client.post(f"/api/v1/compras/requisiciones/{req_uuid}/enviar-aprobacion/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.content)
        self.assertEqual(resp.json()["estado"], "PENDIENTE_APROBACION")

        resp = self.api_client.post(f"/api/v1/compras/requisiciones/{req_uuid}/aprobar/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.content)
        self.assertEqual(resp.json()["estado"], "APROBADA")

        # ya no se puede eliminar (no BORRADOR)
        resp = self.api_client.delete(f"/api/v1/compras/requisiciones/{req_uuid}/")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST, resp.content)

    def test_rechazar_sin_motivo_via_api_es_422(self):
        req_uuid = self._crear_borrador()
        self.api_client.post(f"/api/v1/compras/requisiciones/{req_uuid}/enviar-aprobacion/")

        resp = self.api_client.post(
            f"/api/v1/compras/requisiciones/{req_uuid}/rechazar/", data={}, format="json"
        )
        self.assertEqual(resp.status_code, status.HTTP_422_UNPROCESSABLE_ENTITY, resp.content)

    def test_rechazar_con_motivo_via_api(self):
        req_uuid = self._crear_borrador()
        self.api_client.post(f"/api/v1/compras/requisiciones/{req_uuid}/enviar-aprobacion/")

        resp = self.api_client.post(
            f"/api/v1/compras/requisiciones/{req_uuid}/rechazar/",
            data={"motivo": "No aplica"},
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.content)
        self.assertEqual(resp.json()["estado"], "RECHAZADA")

    def test_transicion_invalida_via_api_es_400(self):
        req_uuid = self._crear_borrador()
        # BORRADOR -> aprobar directo sin pasar por enviar-aprobacion
        resp = self.api_client.post(f"/api/v1/compras/requisiciones/{req_uuid}/aprobar/")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST, resp.content)

    def test_no_se_puede_generar_orden_sin_aprobar(self):
        req_uuid = self._crear_borrador()
        resp = self.api_client.post(
            f"/api/v1/compras/requisiciones/{req_uuid}/crear-orden/",
            data={"orden": {}, "items": []},
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_422_UNPROCESSABLE_ENTITY, resp.content)
