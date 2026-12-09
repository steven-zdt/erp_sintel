"""Politica de aprobacion (decision del usuario, 2026-10-24): lo que crea un ADMIN queda aprobado; lo que crea un
OPERADOR lo aprueba el ADMIN. Aplica a solicitudes de compra y ordenes de compra."""

from datetime import date

from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from apps.approvals.models import SolicitudAprobacion
from apps.compras.models import OrdenCompra, PlantillaOrdenCompra
from apps.compras.requisiciones.services.business_service import RequisicionCompraBusinessService
from apps.compras.services.business_service import OrdenCompraBusinessService
from apps.compras.tests.factories import datos_numeracion_requisicion
from apps.cotizaciones.models import Cotizacion
from apps.empresa.models import Sede
from apps.perfil.models import Perfil
from apps.proveedores.models import Proveedor
from tests.base import SintelTestCase


class PoliticaAprobacionTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        self.sede = Sede.objects.create(nombre="Sede Politica")
        self.admin = Perfil.objects.get_or_create(user=self.user, defaults={"cargo": "Admin"})[0]
        usuario_op = get_user_model().objects.create_user(
            email="operador-politica@sintel.co", password="x-Clave-123", rol="OPERADOR"
        )
        self.operador = Perfil.objects.get_or_create(
            user=usuario_op, defaults={"cargo": "Operador"}
        )[0]
        self.proveedor = Proveedor.objects.create(
            razon_social="Proveedor Politica",
            tipo_documento="NIT",
            numero_documento="900800700",
            activo=True,
        )
        self.plantilla = PlantillaOrdenCompra.objects.create(
            nombre="Plantilla Politica",
            prefijo="POLOC",
            rango_desde=1,
            rango_hasta=1000,
            consecutivo_actual=1,
            vigente=True,
        )
        self._n = 0

    def _crear_requisicion(self, perfil):
        self._n += 1
        cot = Cotizacion.objects.create(
            numero_cotizacion=f"COT-POL-{self._n}", fecha_vencimiento=date.today()
        )
        ok, req, _ = RequisicionCompraBusinessService.crear_requisicion(
            {
                "fecha_necesidad": date.today(),
                "tipo": "BIEN",
                "prioridad": "MEDIA",
                "justificacion": "Politica de aprobacion",
                "observaciones": "",
                "proyecto": None,
                "responsable_aprobacion": None,
                "cotizaciones": [cot],
                **datos_numeracion_requisicion(),
            },
            [
                {
                    "tipo_item": "BIEN",
                    "descripcion": "Item",
                    "cantidad_solicitada": "1",
                    "valor_unitario_estimado": "10000",
                    "porcentaje_iva": "0",
                    "unidad_medida": "UND",
                }
            ],
            self.sede,
            perfil,
        )
        self.assertTrue(ok, req)
        return RequisicionCompraBusinessService.aplicar_politica_de_aprobacion(req, perfil)

    def test_requisicion_de_admin_queda_aprobada_y_la_de_operador_espera_al_admin(self):
        de_admin = self._crear_requisicion(self.admin)
        self.assertEqual(de_admin.estado, "APROBADA")
        self.assertEqual(de_admin._advertencias, [])

        de_operador = self._crear_requisicion(self.operador)
        self.assertEqual(
            de_operador.estado, "PENDIENTE_APROBACION"
        )  # espera al ADMIN (sin solicitud en el Centro)
        # El ADMIN la aprueba despues y entonces ya se puede comprar.
        ok, req, _ = RequisicionCompraBusinessService.aprobar_requisicion(
            str(de_operador.uuid), self.admin, "ok"
        )
        self.assertTrue(ok, req)
        self.assertEqual(req.estado, "APROBADA")

    def _orden(self, perfil):
        req = self._crear_requisicion(self.admin)  # requisicion aprobada de respaldo
        ok, orden, _ = OrdenCompraBusinessService.crear_orden_compra(
            {
                "plantilla": str(self.plantilla.uuid),
                "proveedor": str(self.proveedor.uuid),
                "fecha": date.today(),
                "requisiciones": [str(req.uuid)],
            },
            [
                {
                    "descripcion": "Item OC",
                    "cantidad": "1",
                    "valor_unitario": "10000",
                    "porcentaje_iva": "0",
                }
            ],
            self.sede,
        )
        self.assertTrue(ok, orden)
        return OrdenCompraBusinessService.aplicar_politica_de_aprobacion(orden, perfil)

    def test_orden_de_admin_queda_aprobada_y_la_de_operador_pasa_a_pendiente(self):
        de_admin = self._orden(self.admin)
        self.assertEqual(de_admin.estado, "APROBADA")
        self.assertEqual(de_admin._advertencias, [])

        de_operador = self._orden(self.operador)
        self.assertEqual(de_operador.estado, "PENDIENTE")
        self.assertTrue(
            SolicitudAprobacion.objects.filter(
                objeto_uuid=de_operador.uuid, estado="PENDIENTE"
            ).exists()
        )
        self.assertEqual(OrdenCompra.objects.filter(estado="APROBADA").count(), 1)

    def test_permisos_de_api_operador_crea_pero_solo_el_admin_aprueba(self):
        op = APIClient()
        op.force_authenticate(user=self.operador.user)
        visor = APIClient()
        visor.force_authenticate(
            user=get_user_model().objects.create_user(
                email="visor-politica@sintel.co", password="x-Clave-123", rol="VISOR"
            )
        )
        adm = APIClient()
        adm.force_authenticate(user=self.admin.user)
        base = "/api/v1/compras/requisiciones/"
        assert visor.post(base, {}, format="json").status_code == 403
        assert (
            op.post(base, {}, format="json").status_code != 403
        )  # pasa el permiso (falla por datos)
        req = self._crear_requisicion(self.operador)  # queda PENDIENTE_APROBACION
        assert op.post(f"{base}{req.uuid}/aprobar/", {}, format="json").status_code == 403
        assert (
            op.post(f"{base}{req.uuid}/rechazar/", {"motivo": "x"}, format="json").status_code
            == 403
        )
        r = adm.post(f"{base}{req.uuid}/aprobar/", {"comentario": "ok"}, format="json")
        assert r.status_code == 200, r.content
        assert r.json()["estado"] == "APROBADA"
