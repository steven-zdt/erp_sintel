"""
Tests de la maquina de estados de PeriodoNomina (mision auditoria nomina
DEUDA-23, 2026-09-10).

Antes de este archivo, CERO tests en todo el repo cubrian PeriodoNomina --
la "verificacion end-to-end" documentada en NOMINA_FLUJO_EMPRESARIAL.md §6
fue manual (Django test Client ad-hoc durante esa sesion), nunca persistida.
Cubre: flujo feliz completo, transiciones invalidas, permisos por rol,
anulacion en cascada, bloqueo/desbloqueo, y el guard de "pendientes" en
cerrar_periodo() agregado en esta misma auditoria (DEUDA-22).
"""

from decimal import Decimal
from unittest.mock import patch

from django.test import override_settings
from rest_framework import status

from apps.empleados.models import Contrato, Devengo, Empleado, PeriodoNomina, ResolucionDIAN
from tests.base import APITestCase


@override_settings(ALLOWED_HOSTS=["*"])
class TestPeriodoNominaStateMachine(APITestCase):
    URL = "/api/v1/empleados/periodos-nomina/"

    def setUp(self):
        super().setUp()
        # Estas pruebas cubren la mecanica del Centro de Aprobaciones (solicitud pendiente);
        # la politica ADMIN/OPERADOR se prueba en test_politica_aprobacion_nomina.py.
        patcher = patch(
            "apps.empleados.api.viewsets.aplicar_politica_de_aprobacion", return_value=[]
        )
        patcher.start()
        self.addCleanup(patcher.stop)

        self.empleado = Empleado.objects.create(
            tipo_documento="CC",
            numero_documento="700111222",
            primer_nombre="Carlos",
            primer_apellido="Ramirez",
            email="carlos.ramirez@example.com",
            eps="EPS001",
            afp="AFP001",
            arl="ARL001",
            estado="ACTIVO",
            fecha_ingreso="2020-01-01",
        )
        self.contrato = Contrato.objects.create(
            empleado=self.empleado,
            tipo="INDEF",
            fecha_inicio="2020-01-01",
            salario_mensual=Decimal("2000000.00"),
            estado="ACTIVO",
            activo=True,
        )
        # Resolucion DIAN vigente -- procesar_devengo() la exige para
        # preliquidar (guard de consecutivo), sin ella el empleado cae
        # en 'fallidos' en vez de 'creados'.
        ResolucionDIAN.objects.create(
            numero_resolucion="18760000001",
            prefijo="NE",
            rango_desde=1,
            rango_hasta=100000,
            fecha_resolucion="2024-01-01",
            fecha_inicio="2024-01-01",
            fecha_fin="2030-12-31",
            vigente=True,
        )

    def _crear_periodo(self, periodo_mes="2024-06"):
        res = self.tpost(
            self.URL,
            data={
                "periodo_mes": periodo_mes,
                "fecha_inicio": f"{periodo_mes}-01",
                "fecha_fin": f"{periodo_mes}-30",
                "fecha_pago": f"{periodo_mes}-30",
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
                email="otro-admin-periodo@sintel.co", password="x-Clave-123", rol="ADMIN"
            )
            client = Client()
            client.force_login(otro)
            self._otro_admin_client = client
        return self._otro_admin_client.post(
            f"/api/v1/dashboard/aprobaciones/{solicitud_uuid}/aprobar/",
            content_type="application/json",
        )

    # -- Flujo feliz completo -------------------------------------------------

    def test_flujo_completo_abierto_hasta_cerrado(self):
        periodo_uuid = self._crear_periodo()
        detail_url = f"{self.URL}{periodo_uuid}/"

        res_get = self.tpost(f"{detail_url}preliquidar/")
        self.assertJSONResponse(res_get, status.HTTP_200_OK)
        self.assertEqual(len(res_get.data["creados"]), 1)
        self.assertEqual(len(res_get.data["fallidos"]), 0)

        periodo = PeriodoNomina.objects.get(uuid=periodo_uuid)
        self.assertEqual(periodo.estado, "PRELIQUIDADO")
        self.assertEqual(Devengo.objects.filter(periodo=periodo, anulado=False).count(), 1)

        res_rev = self.tpost(f"{detail_url}enviar-revision/")
        self.assertJSONResponse(res_rev, status.HTTP_200_OK)
        self.assertEqual(res_rev.data["estado"], "EN_REVISION")

        res_resumen = self.tget(f"{detail_url}resumen/")
        self.assertJSONResponse(res_resumen, status.HTTP_200_OK)
        self.assertEqual(res_resumen.data["pendientes"], 0)
        self.assertEqual(res_resumen.data["empleados_incluidos"], 1)

        # LOOP 8 (PLAN_MARCO_APROBACIONES_EMPRESARIAL_SINTEL_LOOP.md):
        # aprobar/ ya no aprueba directo -- enviar-revision/ crea la
        # SolicitudAprobacion real, y la aprobacion pasa por el Centro de
        # Aprobaciones del Dashboard (misma via que Orden de Compra).
        from apps.approvals.models import SolicitudAprobacion

        solicitud = SolicitudAprobacion.objects.get(
            tipo_documento=SolicitudAprobacion.TipoDocumento.PAGO_NOMINA,
            objeto_uuid=periodo_uuid,
            estado=SolicitudAprobacion.Estado.PENDIENTE,
        )
        res_aprob = self._aprobar_con_otro_admin(solicitud.uuid)
        self.assertJSONResponse(res_aprob, status.HTTP_200_OK)

        periodo = PeriodoNomina.objects.get(uuid=periodo_uuid)
        self.assertEqual(periodo.estado, "APROBADO")

        res_pago = self.tpost(f"{detail_url}marcar-pagado/")
        self.assertJSONResponse(res_pago, status.HTTP_200_OK)
        self.assertEqual(res_pago.data["estado"], "PAGADO")

        res_cierre = self.tpost(f"{detail_url}cerrar/")
        self.assertJSONResponse(res_cierre, status.HTTP_200_OK)
        self.assertEqual(res_cierre.data["estado"], "CERRADO")

    # -- Transiciones invalidas -------------------------------------------------

    def test_no_permite_aprobar_directo_nunca(self):
        """LOOP 8 (PLAN_MARCO_APROBACIONES_EMPRESARIAL_SINTEL_LOOP.md): el
        endpoint /aprobar/ ya esta bloqueado SIEMPRE (403), sin importar el
        estado -- aprobar un periodo requiere pasar por el Centro de
        Aprobaciones del Dashboard."""
        periodo_uuid = self._crear_periodo(periodo_mes="2024-07")
        res = self.tpost(f"{self.URL}{periodo_uuid}/aprobar/")
        self.assertJSONResponse(res, status.HTTP_403_FORBIDDEN)

    def test_no_permite_periodo_duplicado_mismo_mes(self):
        self._crear_periodo(periodo_mes="2024-08")
        res2 = self.tpost(
            self.URL,
            data={
                "periodo_mes": "2024-08",
                "fecha_inicio": "2024-08-01",
                "fecha_fin": "2024-08-30",
                "fecha_pago": "2024-08-30",
            },
        )
        self.assertJSONResponse(res2, status.HTTP_400_BAD_REQUEST)

    # -- DEUDA-22: cierre bloqueado con pendientes -------------------------------

    def test_cerrar_bloqueado_si_hay_empleados_pendientes(self):
        periodo_uuid = self._crear_periodo(periodo_mes="2024-09")
        detail_url = f"{self.URL}{periodo_uuid}/"
        self.assertJSONResponse(self.tpost(f"{detail_url}preliquidar/"), status.HTTP_200_OK)

        # Alta de un segundo empleado elegible DESPUES de preliquidar -> queda
        # pendiente (nunca tuvo devengo en este periodo).
        empleado2 = Empleado.objects.create(
            tipo_documento="CC",
            numero_documento="700111333",
            primer_nombre="Ana",
            primer_apellido="Torres",
            email="ana.torres@example.com",
            eps="EPS001",
            afp="AFP001",
            arl="ARL001",
            estado="ACTIVO",
            fecha_ingreso="2024-08-01",
        )
        Contrato.objects.create(
            empleado=empleado2,
            tipo="INDEF",
            fecha_inicio="2024-08-01",
            salario_mensual=Decimal("1800000.00"),
            estado="ACTIVO",
            activo=True,
        )

        self.assertJSONResponse(self.tpost(f"{detail_url}enviar-revision/"), status.HTTP_200_OK)

        # BUG REAL de test preexistente (certificacion E2E DEUDA-31,
        # 2026-10-09): esta prueba llamaba `/aprobar/` directo esperando
        # 200, pero LOOP 8 (PLAN_MARCO_APROBACIONES_EMPRESARIAL_SINTEL_
        # LOOP.md) bloqueo ese endpoint SIEMPRE con 403 -- la prueba
        # hermana de arriba (`test_no_permite_aprobar_directo_nunca`) ya
        # lo confirma, esta nunca se actualizo cuando cambio el contrato.
        # Corregido: aprobar via el Centro de Aprobaciones del Dashboard,
        # mismo patron que `test_flujo_completo_abierto_hasta_cerrado`.
        from apps.approvals.models import SolicitudAprobacion

        solicitud = SolicitudAprobacion.objects.get(
            tipo_documento=SolicitudAprobacion.TipoDocumento.PAGO_NOMINA,
            objeto_uuid=periodo_uuid,
            estado=SolicitudAprobacion.Estado.PENDIENTE,
        )
        self.assertJSONResponse(
            self._aprobar_con_otro_admin(solicitud.uuid),
            status.HTTP_200_OK,
        )
        self.assertJSONResponse(self.tpost(f"{detail_url}marcar-pagado/"), status.HTTP_200_OK)

        res_cierre = self.tpost(f"{detail_url}cerrar/")
        self.assertJSONResponse(res_cierre, status.HTTP_400_BAD_REQUEST)
        self.assertIn("pendientes", res_cierre.data)

        periodo = PeriodoNomina.objects.get(uuid=periodo_uuid)
        self.assertEqual(periodo.estado, "PAGADO", "El periodo NO debe haber avanzado a CERRADO")

    # -- Anulacion en cascada -----------------------------------------------

    def test_anular_periodo_anula_devengos_en_cascada(self):
        periodo_uuid = self._crear_periodo(periodo_mes="2024-10")
        detail_url = f"{self.URL}{periodo_uuid}/"
        self.assertJSONResponse(self.tpost(f"{detail_url}preliquidar/"), status.HTTP_200_OK)

        res_anular = self.tpost(f"{detail_url}anular/")
        self.assertJSONResponse(res_anular, status.HTTP_200_OK)
        self.assertEqual(res_anular.data["estado"], "ANULADO")

        periodo = PeriodoNomina.objects.get(uuid=periodo_uuid)
        self.assertFalse(Devengo.objects.filter(periodo=periodo, anulado=False).exists())
        self.assertTrue(Devengo.objects.filter(periodo=periodo, anulado=True).exists())

    # -- Bloqueo / desbloqueo -------------------------------------------------

    def test_bloquear_y_desbloquear_periodo(self):
        periodo_uuid = self._crear_periodo(periodo_mes="2024-11")
        detail_url = f"{self.URL}{periodo_uuid}/"

        res_bloq = self.tpost(f"{detail_url}bloquear/")
        self.assertJSONResponse(res_bloq, status.HTTP_200_OK)
        self.assertEqual(res_bloq.data["estado"], "BLOQUEADO")

        res_desbloq = self.tpost(f"{detail_url}desbloquear/", data={"estado_destino": "ABIERTO"})
        self.assertJSONResponse(res_desbloq, status.HTTP_200_OK)
        self.assertEqual(res_desbloq.data["estado"], "ABIERTO")

    # -- Permisos por rol (backend es la autoridad, no la UI) ----------------

    def test_visor_no_puede_preliquidar(self):
        periodo_uuid = self._crear_periodo(periodo_mes="2024-12")
        self._set_rol("VISOR")
        res = self.tpost(f"{self.URL}{periodo_uuid}/preliquidar/")
        self.assertJSONResponse(res, status.HTTP_403_FORBIDDEN)

    def test_operador_no_puede_aprobar(self):
        periodo_uuid = self._crear_periodo(periodo_mes="2025-01")
        detail_url = f"{self.URL}{periodo_uuid}/"
        self.assertJSONResponse(self.tpost(f"{detail_url}preliquidar/"), status.HTTP_200_OK)
        self.assertJSONResponse(self.tpost(f"{detail_url}enviar-revision/"), status.HTTP_200_OK)

        self._set_rol("OPERADOR")
        res = self.tpost(f"{detail_url}aprobar/")
        self.assertJSONResponse(res, status.HTTP_403_FORBIDDEN)
