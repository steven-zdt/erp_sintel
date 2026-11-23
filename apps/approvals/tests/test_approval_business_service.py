"""
PLAN_CENTRO_APROBACIONES_DASHBOARD_COMPRAS.md Fases 1-4: motor generico de
Solicitudes de Aprobacion, sin enganche todavia al flujo real de
Requisiciones (RequisicionCompraBusinessService.enviar_a_aprobacion()
creando la solicitud es Fase 5, DEFERRED) -- estos tests llaman
ApprovalBusinessService directo, simulando lo que Fase 5 hara.
"""

from datetime import date, timedelta

from django.contrib.auth import get_user_model

from apps.approvals.models import SolicitudAprobacion, SolicitudAprobacionHistorial
from apps.approvals.services.business_service import ApprovalBusinessService
from apps.compras.requisiciones.services.business_service import (
    RequisicionCompraBusinessService,
)
from apps.compras.tests.factories import datos_numeracion_requisicion
from apps.cotizaciones.models import Cotizacion
from apps.empresa.models import Sede
from apps.perfil.models import Perfil
from tests.base import SintelTestCase


class ApprovalBusinessServiceTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        self.sede = Sede.objects.create(nombre="Sede Approvals")
        self.solicitante = Perfil.objects.get_or_create(
            user=self.user,
            defaults={"cargo": "Analista"},
        )[0]
        # Un segundo perfil para los tests que aprueban la solicitud de otro.
        self.aprobador = Perfil.objects.get_or_create(
            user=get_user_model().objects.create_user(
                email="aprobador-approvals@sintel.co",
                password="x-Clave-123",
                rol="ADMIN",
            ),
            defaults={"cargo": "Aprobador"},
        )[0]
        self.cotizacion = Cotizacion.objects.create(
            numero_cotizacion="COT-APPROVALS-1",
            fecha_vencimiento=date.today() + timedelta(days=30),
        )
        self.requisicion = self._crear_requisicion_borrador()

    def _crear_requisicion_borrador(self):
        ok, req, code = RequisicionCompraBusinessService.crear_requisicion(
            {
                "fecha_necesidad": date.today() + timedelta(days=5),
                "tipo": "BIEN",
                "prioridad": "MEDIA",
                "justificacion": "Requisicion de prueba para el motor de aprobaciones",
                "observaciones": "",
                "proyecto": None,
                "responsable_aprobacion": None,
                "cotizaciones": [self.cotizacion],
                **datos_numeracion_requisicion(),
            },
            [
                {
                    "tipo_item": "BIEN",
                    "descripcion": "Item aprobaciones",
                    "cantidad_solicitada": "1",
                    "valor_unitario_estimado": "10000",
                    "porcentaje_iva": "0",
                    "unidad_medida": "UND",
                }
            ],
            self.sede,
            self.solicitante,
        )
        self.assertTrue(ok, req)
        return req

    def _enviar_a_aprobacion(self):
        ok, req, code = RequisicionCompraBusinessService.enviar_a_aprobacion(
            str(self.requisicion.uuid)
        )
        self.assertTrue(ok, req)
        return req

    # ── crear_solicitud ──────────────────────────────────────────────────

    def test_crear_solicitud_requisicion_valida(self):
        # NOTA (Fase 5, implementada mas tarde en la misma sesion que este
        # test): `RequisicionCompraBusinessService.enviar_a_aprobacion()`
        # ahora crea la SolicitudAprobacion como side-effect real -- llamarlo
        # aqui antes de `crear_solicitud()` ya no prueba el camino de
        # creacion fresca (201), sino el de idempotencia/reuso (200), que ya
        # cubre `test_crear_solicitud_es_idempotente_no_duplica_pendiente`
        # mas abajo. Se retira esa llamada para que este test siga probando
        # lo que su nombre promete: crear_solicitud() sobre una Requisicion
        # sin ninguna SolicitudAprobacion previa.
        ok, solicitud, code = ApprovalBusinessService.crear_solicitud(
            tipo_documento=SolicitudAprobacion.TipoDocumento.REQUISICION,
            objeto_uuid=self.requisicion.uuid,
            solicitante=self.solicitante,
            snapshot={"valor": "10000"},
        )
        self.assertTrue(ok, solicitud)
        self.assertEqual(code, 201)
        self.assertEqual(solicitud.estado, SolicitudAprobacion.Estado.PENDIENTE)
        self.assertEqual(
            SolicitudAprobacionHistorial.objects.filter(
                solicitud=solicitud, evento="CREADA"
            ).count(),
            1,
        )

    def test_crear_solicitud_documento_inexistente_es_rechazada(self):
        ok, result, code = ApprovalBusinessService.crear_solicitud(
            tipo_documento=SolicitudAprobacion.TipoDocumento.REQUISICION,
            objeto_uuid="00000000-0000-0000-0000-000000000000",
            solicitante=self.solicitante,
            snapshot={},
        )
        self.assertFalse(ok)
        self.assertEqual(code, 400)

    def test_crear_solicitud_tipo_documento_invalido_es_rechazada(self):
        ok, result, code = ApprovalBusinessService.crear_solicitud(
            tipo_documento="TIPO_NO_SOPORTADO",
            objeto_uuid=self.requisicion.uuid,
            solicitante=self.solicitante,
            snapshot={},
        )
        self.assertFalse(ok)
        self.assertEqual(code, 400)

    def test_crear_solicitud_sin_perfil_es_rechazada_sin_500(self):
        ok, result, code = ApprovalBusinessService.crear_solicitud(
            tipo_documento=SolicitudAprobacion.TipoDocumento.REQUISICION,
            objeto_uuid=self.requisicion.uuid,
            solicitante=None,
        )
        self.assertFalse(ok)
        self.assertEqual(code, 422)
        self.assertEqual(result["error"], "perfil_requerido")
        self.assertFalse(SolicitudAprobacion.objects.exists())

    def test_eliminar_cotizacion_cancela_su_solicitud_pendiente(self):
        """ERP paso 11: borrar el documento no deja la solicitud huerfana
        PENDIENTE en la bandeja/KPIs del Centro."""
        from apps.approvals.services.selectors import SolicitudAprobacionSelector
        from apps.cotizaciones.services.business_service import CotizacionService

        # La de setUp esta vinculada a la requisicion (FK PROTECT).
        cotizacion = Cotizacion.objects.create(
            numero_cotizacion="COT-APPROVALS-DEL",
            fecha_vencimiento=date.today() + timedelta(days=30),
        )
        ok, solicitud, code = ApprovalBusinessService.crear_solicitud(
            tipo_documento=SolicitudAprobacion.TipoDocumento.COTIZACION,
            objeto_uuid=cotizacion.uuid,
            solicitante=self.solicitante,
        )
        self.assertTrue(ok, solicitud)
        self.assertEqual(SolicitudAprobacionSelector.get_resumen()["pendientes"], 1)

        CotizacionService.eliminar_cotizacion(cotizacion)

        solicitud.refresh_from_db()
        self.assertEqual(solicitud.estado, SolicitudAprobacion.Estado.CANCELADA)
        self.assertTrue(
            SolicitudAprobacionHistorial.objects.filter(
                solicitud=solicitud, evento="CANCELADA"
            ).exists()
        )
        self.assertEqual(SolicitudAprobacionSelector.get_resumen()["pendientes"], 0)

    def test_crear_solicitud_es_idempotente_no_duplica_pendiente(self):
        self._enviar_a_aprobacion()
        ok1, sol1, _ = ApprovalBusinessService.crear_solicitud(
            tipo_documento=SolicitudAprobacion.TipoDocumento.REQUISICION,
            objeto_uuid=self.requisicion.uuid,
            solicitante=self.solicitante,
            snapshot={},
        )
        ok2, sol2, _ = ApprovalBusinessService.crear_solicitud(
            tipo_documento=SolicitudAprobacion.TipoDocumento.REQUISICION,
            objeto_uuid=self.requisicion.uuid,
            solicitante=self.solicitante,
            snapshot={},
        )
        self.assertTrue(ok1)
        self.assertTrue(ok2)
        self.assertEqual(sol1.id, sol2.id)
        self.assertEqual(
            SolicitudAprobacion.objects.filter(objeto_uuid=self.requisicion.uuid).count(), 1
        )

    # ── aprobar / rechazar ───────────────────────────────────────────────

    def _crear_pendiente(self):
        self._enviar_a_aprobacion()
        ok, solicitud, _ = ApprovalBusinessService.crear_solicitud(
            tipo_documento=SolicitudAprobacion.TipoDocumento.REQUISICION,
            objeto_uuid=self.requisicion.uuid,
            solicitante=self.solicitante,
        )
        self.assertTrue(ok, solicitud)
        return solicitud

    def test_aprobar_delega_al_business_service_del_dominio(self):
        """#26 del plan: nunca `objeto.estado = 'APROBADA'` directo -- la
        aprobacion real de la Requisicion debe pasar por
        RequisicionCompraBusinessService.aprobar_requisicion()."""
        solicitud = self._crear_pendiente()
        ok, solicitud, code = ApprovalBusinessService.aprobar(
            str(solicitud.uuid),
            self.aprobador,
        )
        self.assertTrue(ok, solicitud)
        self.assertEqual(solicitud.estado, SolicitudAprobacion.Estado.APROBADA)
        self.requisicion.refresh_from_db()
        self.assertEqual(self.requisicion.estado, "APROBADA")
        self.assertEqual(
            SolicitudAprobacionHistorial.objects.filter(
                solicitud=solicitud, evento="APROBADA"
            ).count(),
            1,
        )

    def test_aprobar_dos_veces_es_idempotente(self):
        """#28 del plan: doble aprobacion (concurrencia o doble clic) nunca
        duplica efectos ni el historial de la segunda transicion real."""
        solicitud = self._crear_pendiente()
        ApprovalBusinessService.aprobar(str(solicitud.uuid), self.aprobador)
        ok2, solicitud2, code2 = ApprovalBusinessService.aprobar(
            str(solicitud.uuid), self.aprobador
        )
        self.assertTrue(ok2, solicitud2)
        self.assertEqual(solicitud2.estado, SolicitudAprobacion.Estado.APROBADA)
        self.assertEqual(
            SolicitudAprobacionHistorial.objects.filter(
                solicitud=solicitud, evento="APROBADA"
            ).count(),
            1,
        )

    def test_devolver_sin_comentario_es_rechazado(self):
        """LOOP 2 (PLAN_MARCO_APROBACIONES_EMPRESARIAL_SINTEL_LOOP.md):
        rechazar() fue reemplazado por devolver_para_correccion() -- el
        comentario es obligatorio (#8 del plan)."""
        solicitud = self._crear_pendiente()
        ok, result, code = ApprovalBusinessService.devolver_para_correccion(
            str(solicitud.uuid), self.solicitante, ""
        )
        self.assertFalse(ok)
        self.assertEqual(code, 422)

    def test_devolver_con_comentario_delega_al_business_service_del_dominio(self):
        solicitud = self._crear_pendiente()
        ok, solicitud, code = ApprovalBusinessService.devolver_para_correccion(
            str(solicitud.uuid),
            self.solicitante,
            "No aplica para este periodo",
        )
        self.assertTrue(ok, solicitud)
        self.assertEqual(solicitud.estado, SolicitudAprobacion.Estado.DEVUELTA_CORRECCION)
        self.assertEqual(solicitud.comentario_devolucion, "No aplica para este periodo")
        self.requisicion.refresh_from_db()
        # Vocabulario propio de Requisicion (domain-level, no cambia con
        # LOOP 2 -- ver #2.1 del plan: "las apps de negocio conservan sus
        # propios estados/lifecycle").
        self.assertEqual(self.requisicion.estado, "RECHAZADA")

    def test_aprobar_solicitud_inexistente_falla(self):
        ok, result, code = ApprovalBusinessService.aprobar(
            "00000000-0000-0000-0000-000000000000",
            self.solicitante,
        )
        self.assertFalse(ok)
        self.assertEqual(code, 404)

    def test_admin_aprueba_su_propia_solicitud_y_queda_marcada(self):
        """Decision del usuario 2026-11-23 (revierte A7): el ADMIN no necesita otro aprobador."""
        solicitud = self._crear_pendiente()
        self.assertEqual(self.solicitante.rol, "ADMIN")
        ok, result, code = ApprovalBusinessService.aprobar(str(solicitud.uuid), self.solicitante)
        self.assertTrue(ok, result)
        self.assertEqual(code, 200)
        solicitud.refresh_from_db()
        self.assertEqual(solicitud.estado, SolicitudAprobacion.Estado.APROBADA)

    def test_quien_no_es_admin_no_aprueba_su_propia_solicitud(self):
        solicitud = self._crear_pendiente()
        self.solicitante.user.rol = "OPERADOR"
        self.solicitante.user.is_superuser = False
        self.solicitante.user.save()
        ok, result, code = ApprovalBusinessService.aprobar(str(solicitud.uuid), self.solicitante)
        self.assertFalse(ok)
        self.assertEqual(code, 403)
        self.assertEqual(result["error"], "autoaprobacion_no_permitida")
        solicitud.refresh_from_db()
        self.assertEqual(solicitud.estado, SolicitudAprobacion.Estado.PENDIENTE)

    def test_aprobar_la_propia_solicitud_ya_decidida_no_filtra_el_bloqueo(self):
        """Una solicitud que ya no esta PENDIENTE responde por el camino de
        idempotencia (#28), no por el bloqueo de autoaprobacion -- el orden
        de los chequeos en aprobar() no debe cambiar este comportamiento."""
        solicitud = self._crear_pendiente()
        ApprovalBusinessService.aprobar(str(solicitud.uuid), self.aprobador)

        ok, result, code = ApprovalBusinessService.aprobar(
            str(solicitud.uuid),
            self.solicitante,
        )
        self.assertTrue(ok, result)
        self.assertEqual(code, 200)

    def test_aprobar_requisicion_directo_cierra_la_solicitud_sin_pasar_por_approvals(self):
        """El camino actual real (boton "Aprobar" de la UI de Requisiciones
        llama a RequisicionCompraBusinessService.aprobar_requisicion()
        directo, sin pasar por ApprovalBusinessService) debe dejar la
        SolicitudAprobacion correctamente cerrada de todos modos -- nunca
        debe quedar PENDIENTE para siempre solo porque no se uso el Centro
        de Aprobaciones (que todavia no existe, Fase 7/8)."""
        solicitud = self._crear_pendiente()
        ok, req, code = RequisicionCompraBusinessService.aprobar_requisicion(
            str(self.requisicion.uuid),
            usuario=self.solicitante,
        )
        self.assertTrue(ok, req)
        solicitud.refresh_from_db()
        self.assertEqual(solicitud.estado, SolicitudAprobacion.Estado.APROBADA)
        self.assertEqual(
            SolicitudAprobacionHistorial.objects.filter(
                solicitud=solicitud, evento="APROBADA"
            ).count(),
            1,
        )

    def test_aprobar_bloqueado_si_el_documento_cambio_desde_el_envio(self):
        """#13 del plan: revalidar snapshot antes de aprobar. Si el
        documento cambio (simulado aqui forzando el snapshot guardado a un
        valor distinto -- en este codebase editar una requisicion
        PENDIENTE_APROBACION ya esta bloqueado por otra via, pero la
        revalidacion es defensa en profundidad, no la unica linea)."""
        solicitud = self._crear_pendiente()
        solicitud.snapshot_financiero["valor"] = "999999.00"
        solicitud.save(update_fields=["snapshot_financiero"])

        ok, result, code = ApprovalBusinessService.aprobar(str(solicitud.uuid), self.aprobador)
        self.assertFalse(ok)
        self.assertEqual(code, 409)
        self.assertEqual(result["error"], "documento_modificado")
        solicitud.refresh_from_db()
        self.assertEqual(solicitud.estado, SolicitudAprobacion.Estado.PENDIENTE)
        self.requisicion.refresh_from_db()
        self.assertEqual(self.requisicion.estado, "PENDIENTE_APROBACION")
