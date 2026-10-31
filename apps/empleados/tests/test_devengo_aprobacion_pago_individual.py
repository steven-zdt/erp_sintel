"""
Tests de DEUDA-31 (nucleo): aprobacion/pago INDIVIDUAL por Devengo dentro
de un periodo (AUDITORIA_FLUJO_EMPLEADOS.md, implementado 2026-10-09).

Antes de este archivo, CERO tests automatizados cubrian este flujo -- la
verificacion previa fue manual (shell + navegador real, chrome-devtools
MCP, documentada en OPEN_FINDINGS.md). Cubre: flujo feliz completo
(enviar a revision -> aprobar via Centro de Aprobaciones -> marcar
pagado), transiciones invalidas bloqueadas por el backend (nunca solo
por la UI), idempotencia de enviar-revision/aprobar, y permisos por rol.
Mismo patron de fixtures/helpers que test_periodo_nomina_state_machine.py
y test_liquidacion_individual_por_periodo.py -- no se inventa un segundo
patron de test.
"""

from decimal import Decimal
from unittest.mock import patch

from django.test import override_settings
from rest_framework import status

from apps.empleados.models import Contrato, Devengo, Empleado, PeriodoNomina, ResolucionDIAN
from apps.empresa.models import Empresa
from tests.base import APITestCase


@override_settings(ALLOWED_HOSTS=["*"])
class TestDevengoAprobacionPagoIndividual(APITestCase):
    URL_PERIODOS = "/api/v1/empleados/periodos-nomina/"
    URL_DEVENGOS = "/api/v1/empleados/devengos/"
    URL_APROBACIONES = "/api/v1/dashboard/aprobaciones/"

    def setUp(self):
        super().setUp()
        # Estas pruebas cubren la mecanica del Centro de Aprobaciones (solicitud pendiente);
        # la politica ADMIN/OPERADOR se prueba en test_politica_aprobacion_nomina.py.
        patcher = patch(
            "apps.empleados.api.viewsets.aplicar_politica_de_aprobacion", return_value=[]
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.empresa = Empresa.objects.first()
        ResolucionDIAN.objects.create(
            numero_resolucion="18760000031",
            prefijo="NE",
            rango_desde=1,
            rango_hasta=100000,
            fecha_resolucion="2024-01-01",
            fecha_inicio="2024-01-01",
            fecha_fin="2030-12-31",
            vigente=True,
        )

        self.periodo_uuid = self._crear_periodo()
        self.devengo_uuid = self._crear_devengo_liquidado()

    def _crear_periodo(self, periodo_mes="2024-06"):
        res = self.tpost(
            self.URL_PERIODOS,
            data={
                "periodo_mes": periodo_mes,
                "fecha_inicio": f"{periodo_mes}-01",
                "fecha_fin": f"{periodo_mes}-15",
                "fecha_pago": f"{periodo_mes}-15",
            },
        )
        self.assertJSONResponse(res, status.HTTP_201_CREATED)
        return res.data["uuid"]

    def _crear_empleado_con_contrato(self, doc, nombre, salario="2000000.00"):
        empleado = Empleado.objects.create(
            tipo_documento="CC",
            numero_documento=doc,
            primer_nombre=nombre,
            primer_apellido="Test",
            email=f"{doc}@example.com",
            eps="EPS001",
            afp="AFP001",
            arl="ARL001",
            estado="ACTIVO",
            fecha_ingreso="2020-01-01",
        )
        contrato = Contrato.objects.create(
            empleado=empleado,
            tipo="INDEF",
            fecha_inicio="2020-01-01",
            salario_mensual=Decimal(salario),
            estado="ACTIVO",
            activo=True,
        )
        return empleado.id, contrato.id

    def _crear_devengo_liquidado(self, dias="10", fecha_pago="2024-06-15", doc="800131001"):
        emp_id, contrato_id = self._crear_empleado_con_contrato(doc, "Individual")
        res = self.tpost(
            self.URL_DEVENGOS,
            data={
                "empleado": emp_id,
                "contrato": contrato_id,
                "periodo": self.periodo_uuid,
                "periodo_mes": fecha_pago[:7],
                "dias_laborados": dias,
                "fecha_pago": fecha_pago,
            },
        )
        self.assertJSONResponse(res, status.HTTP_201_CREATED)
        return res.data["uuid"]

    def _set_rol(self, rol):
        type(self.user).objects.filter(pk=self.user.pk).update(rol=rol)
        self.user.refresh_from_db()

    def _aprobar_con_otro_admin(self, solicitud_uuid):
        """Hallazgo A7 (2026-10-30): el motor generico ya no permite
        aprobador == solicitante -- estos tests enviaban y aprobaban con el
        mismo `self.user` (son pruebas de la mecanica del Centro de
        Aprobaciones, no de la politica ADMIN/OPERADOR, que vive en
        test_politica_aprobacion_nomina.py); aprueban con un segundo ADMIN."""
        from django.test import Client

        if not hasattr(self, "_otro_admin_client"):
            from django.contrib.auth import get_user_model

            otro = get_user_model().objects.create_user(
                email="otro-admin-devengo@sintel.co", password="x-Clave-123", rol="ADMIN"
            )
            client = Client()
            client.force_login(otro)
            self._otro_admin_client = client
        return self._otro_admin_client.post(
            f"{self.URL_APROBACIONES}{solicitud_uuid}/aprobar/",
            content_type="application/json",
        )

    def _solicitud_pendiente(self):
        from apps.approvals.models import SolicitudAprobacion

        return SolicitudAprobacion.objects.get(
            tipo_documento=SolicitudAprobacion.TipoDocumento.PAGO_NOMINA_INDIVIDUAL,
            objeto_uuid=self.devengo_uuid,
            estado=SolicitudAprobacion.Estado.PENDIENTE,
        )

    # -- Flujo feliz completo: pendiente -> aprobado -> pagado ---------------

    def test_flujo_completo_pendiente_hasta_pagado(self):
        detail_url = f"{self.URL_DEVENGOS}{self.devengo_uuid}/"

        res_rev = self.tpost(f"{detail_url}enviar-revision/")
        self.assertJSONResponse(res_rev, status.HTTP_200_OK)
        # "Enviar a revision" NO cambia estado_pago por si mismo -- solo crea
        # la SolicitudAprobacion. El cambio real ocurre al aprobar.
        self.assertEqual(res_rev.data["estado_pago"], "PENDIENTE")

        solicitud = self._solicitud_pendiente()
        res_aprob = self._aprobar_con_otro_admin(solicitud.uuid)
        self.assertJSONResponse(res_aprob, status.HTTP_200_OK)

        devengo = Devengo.objects.get(uuid=self.devengo_uuid)
        self.assertEqual(devengo.estado_pago, "APROBADO")
        self.assertIsNotNone(devengo.aprobado_por)
        self.assertIsNotNone(devengo.fecha_aprobacion)

        res_pago = self.tpost(f"{detail_url}marcar-pagado/")
        self.assertJSONResponse(res_pago, status.HTTP_200_OK)
        self.assertEqual(res_pago.data["estado_pago"], "PAGADO")

        devengo = Devengo.objects.get(uuid=self.devengo_uuid)
        self.assertEqual(devengo.estado_pago, "PAGADO")
        self.assertIsNotNone(devengo.pagado_por)
        self.assertIsNotNone(devengo.fecha_pago_real)

    # -- Transiciones invalidas (backend es la autoridad, no la UI) ----------

    def test_no_permite_aprobar_directo_nunca(self):
        """Igual criterio que PeriodoNominaViewSet.aprobar(): el endpoint
        /aprobar/ de Devengo esta bloqueado SIEMPRE (403) -- la aprobacion
        real solo pasa por el Centro de Aprobaciones del Dashboard."""
        res = self.tpost(f"{self.URL_DEVENGOS}{self.devengo_uuid}/aprobar/")
        self.assertJSONResponse(res, status.HTTP_403_FORBIDDEN)

    def test_no_permite_marcar_pagado_sin_aprobar(self):
        """Intentar eludir el flujo (pagar directo, sin pasar por enviar-
        revision/aprobar) debe fallar en el backend, no solo estar oculto
        en la UI."""
        res = self.tpost(f"{self.URL_DEVENGOS}{self.devengo_uuid}/marcar-pagado/")
        self.assertJSONResponse(res, status.HTTP_400_BAD_REQUEST)
        self.assertIn("estado_pago", res.data)

        devengo = Devengo.objects.get(uuid=self.devengo_uuid)
        self.assertEqual(devengo.estado_pago, "PENDIENTE")

    def test_no_permite_marcar_pagado_dos_veces(self):
        detail_url = f"{self.URL_DEVENGOS}{self.devengo_uuid}/"
        self.tpost(f"{detail_url}enviar-revision/")
        solicitud = self._solicitud_pendiente()
        self.assertJSONResponse(self._aprobar_con_otro_admin(solicitud.uuid), status.HTTP_200_OK)
        self.assertJSONResponse(self.tpost(f"{detail_url}marcar-pagado/"), status.HTTP_200_OK)

        res2 = self.tpost(f"{detail_url}marcar-pagado/")
        self.assertJSONResponse(res2, status.HTTP_400_BAD_REQUEST)

    # -- Idempotencia ----------------------------------------------------------

    def test_enviar_revision_es_idempotente(self):
        detail_url = f"{self.URL_DEVENGOS}{self.devengo_uuid}/"
        self.assertJSONResponse(self.tpost(f"{detail_url}enviar-revision/"), status.HTTP_200_OK)
        self.assertJSONResponse(self.tpost(f"{detail_url}enviar-revision/"), status.HTTP_200_OK)

        from apps.approvals.models import SolicitudAprobacion

        total = SolicitudAprobacion.objects.filter(
            tipo_documento=SolicitudAprobacion.TipoDocumento.PAGO_NOMINA_INDIVIDUAL,
            objeto_uuid=self.devengo_uuid,
        ).count()
        self.assertEqual(total, 1, "Enviar a revision 2 veces no debe duplicar la solicitud")

    def test_aprobar_dos_veces_no_falla_ni_duplica_efectos(self):
        detail_url = f"{self.URL_DEVENGOS}{self.devengo_uuid}/"
        self.tpost(f"{detail_url}enviar-revision/")
        solicitud = self._solicitud_pendiente()

        res1 = self._aprobar_con_otro_admin(solicitud.uuid)
        self.assertJSONResponse(res1, status.HTTP_200_OK)

        devengo = Devengo.objects.get(uuid=self.devengo_uuid)
        fecha_aprobacion_1 = devengo.fecha_aprobacion

        # Doble clic / reintento de red: la 2a aprobacion sobre la misma
        # solicitud (ya no PENDIENTE) no debe lanzar error ni recalcular.
        res2 = self._aprobar_con_otro_admin(solicitud.uuid)
        self.assertJSONResponse(res2, status.HTTP_200_OK)

        devengo = Devengo.objects.get(uuid=self.devengo_uuid)
        self.assertEqual(devengo.estado_pago, "APROBADO")
        self.assertEqual(
            devengo.fecha_aprobacion,
            fecha_aprobacion_1,
            "Aprobar 2 veces no debe reescribir fecha_aprobacion",
        )

    # -- Devolver para correccion (motivo obligatorio, queda en historial) ---

    def test_devolver_para_correccion_exige_motivo_y_no_cambia_estado_pago(self):
        """Certificacion E2E (item 3/8): revisar -> devolver (no solo
        aprobar). El comentario es obligatorio (mismo criterio que
        Requisicion/OrdenCompra/Proyecto) y queda en el historial de la
        SolicitudAprobacion; Devengo.estado_pago no cambia (sigue
        PENDIENTE, nunca llego a aprobarse)."""
        detail_url = f"{self.URL_DEVENGOS}{self.devengo_uuid}/"
        self.tpost(f"{detail_url}enviar-revision/")
        solicitud = self._solicitud_pendiente()

        from apps.approvals.services.business_service import ApprovalBusinessService

        perfil = self.perfil

        # Sin comentario: rechazado (422), no es un 500 ni un no-op silencioso.
        ok, data, status_code = ApprovalBusinessService.devolver_para_correccion(
            str(solicitud.uuid), aprobador=perfil, comentario=""
        )
        self.assertFalse(ok)
        self.assertEqual(status_code, 422)

        ok, data, status_code = ApprovalBusinessService.devolver_para_correccion(
            str(solicitud.uuid),
            aprobador=perfil,
            comentario="Dias laborados incorrectos, corregir y reenviar.",
        )
        self.assertTrue(ok)
        self.assertEqual(status_code, 200)

        from apps.approvals.models import SolicitudAprobacion

        solicitud.refresh_from_db()
        self.assertEqual(solicitud.estado, SolicitudAprobacion.Estado.DEVUELTA_CORRECCION)
        self.assertEqual(
            solicitud.comentario_devolucion,
            "Dias laborados incorrectos, corregir y reenviar.",
        )
        devengo = Devengo.objects.get(uuid=self.devengo_uuid)
        self.assertEqual(devengo.estado_pago, "PENDIENTE")

    # -- Permisos por rol (backend es la autoridad) ---------------------------

    def test_visor_no_puede_enviar_revision_ni_marcar_pagado(self):
        """DevengoViewSet usa permiso binario IsTenantAdminOrReadOnly (no
        granular por accion como PeriodoNominaViewSet) -- VISOR/OPERADOR
        quedan bloqueados igual en POST, comportamiento ya existente para
        `anular`, aqui confirmado tambien para las 2 acciones nuevas."""
        self._set_rol("VISOR")
        detail_url = f"{self.URL_DEVENGOS}{self.devengo_uuid}/"
        res1 = self.tpost(f"{detail_url}enviar-revision/")
        self.assertJSONResponse(res1, status.HTTP_403_FORBIDDEN)
        res2 = self.tpost(f"{detail_url}marcar-pagado/")
        self.assertJSONResponse(res2, status.HTTP_403_FORBIDDEN)

    # -- Resolver del registry (nivel servicio) ---------------------------

    def test_resolver_solo_devuelve_devengos_existentes(self):
        """ERP single-tenant: el aislamiento por empresa_id del CRM ya no
        aplica; el registry resuelve el Devengo real por uuid y nunca un
        uuid inexistente."""
        from apps.approvals.services.business_service import (
            _resolver_pago_nomina_individual,
        )

        self.assertIsNotNone(_resolver_pago_nomina_individual(self.devengo_uuid))
        self.assertIsNone(_resolver_pago_nomina_individual("00000000-0000-0000-0000-000000000000"))

    # -- Integracion con el estado del periodo (DEUDA-31, gap documentado) ---

    def test_cierre_de_periodo_no_depende_del_estado_pago_individual(self):
        """GAP CONOCIDO Y DOCUMENTADO (AUDITORIA_FLUJO_EMPLEADOS.md,
        OPEN_FINDINGS.md 2026-10-09): la maquina de PeriodoNomina
        (enviar-revision/aprobar/marcar-pagado/cerrar a nivel de periodo)
        es completamente independiente de `Devengo.estado_pago`. Este test
        no afirma que ESTE bien -- fija (pin) el comportamiento REAL actual
        para que cualquier cambio futuro sea deliberado: un periodo puede
        llegar a CERRADO con todos sus Devengo todavia en PENDIENTE a nivel
        individual.

        `preliquidar/` es obligatorio aqui (unica transicion real
        ABIERTO->PRELIQUIDADO) aunque el unico empleado elegible ya este
        liquidado individualmente desde setUp() -- BUG REAL encontrado al
        escribir este mismo test: antes de la correccion en
        `preliquidar_periodo()` (ver business_service.py), esto lanzaba
        400 ("Ningun empleado elegible pudo preliquidarse") porque
        `EmpleadoSelector.get_disponibles_para_periodo()` ya no devuelve a
        nadie (todos liquidados), bloqueando para siempre la unica via de
        avance del periodo. Corregido: "nada que preliquidar porque ya
        esta todo liquidado" ya no se trata como error."""
        detail_periodo = f"{self.URL_PERIODOS}{self.periodo_uuid}/"

        res_preliq = self.tpost(f"{detail_periodo}preliquidar/")
        self.assertJSONResponse(res_preliq, status.HTTP_200_OK)
        self.assertEqual(res_preliq.data["creados"], [])
        self.assertEqual(res_preliq.data["fallidos"], [])
        periodo = PeriodoNomina.objects.get(uuid=self.periodo_uuid)
        self.assertEqual(periodo.estado, "PRELIQUIDADO")

        self.assertJSONResponse(self.tpost(f"{detail_periodo}enviar-revision/"), status.HTTP_200_OK)
        from apps.approvals.models import SolicitudAprobacion

        solicitud_periodo = SolicitudAprobacion.objects.get(
            tipo_documento=SolicitudAprobacion.TipoDocumento.PAGO_NOMINA,
            objeto_uuid=self.periodo_uuid,
            estado=SolicitudAprobacion.Estado.PENDIENTE,
        )
        self.assertJSONResponse(
            self._aprobar_con_otro_admin(solicitud_periodo.uuid),
            status.HTTP_200_OK,
        )
        self.assertJSONResponse(self.tpost(f"{detail_periodo}marcar-pagado/"), status.HTTP_200_OK)

        res_cierre = self.tpost(f"{detail_periodo}cerrar/")
        self.assertJSONResponse(res_cierre, status.HTTP_200_OK)
        self.assertEqual(res_cierre.data["estado"], "CERRADO")

        devengo = Devengo.objects.get(uuid=self.devengo_uuid)
        self.assertEqual(
            devengo.estado_pago,
            "PENDIENTE",
            "Confirma el gap: el periodo cerro sin que este Devengo "
            "pasara individualmente por revision/aprobacion/pago.",
        )
