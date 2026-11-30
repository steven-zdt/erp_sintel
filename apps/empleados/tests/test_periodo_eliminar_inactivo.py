"""
Eliminar periodos: el ADMIN borra un periodo en cualquier estado, con sus nominas y documentos, aun si la
DIAN acepto alguno (con aviso). Decision del usuario 2026-11-30.
"""

from decimal import Decimal
from unittest.mock import patch

from django.test import override_settings
from rest_framework import status

from apps.empleados.models import (
    Contrato,
    Devengo,
    Empleado,
    PeriodoNomina,
    ResolucionDIAN,
    TransmisionNominaDIAN,
)
from tests.base import APITestCase


@override_settings(ALLOWED_HOSTS=["*"])
class TestEliminarPeriodoInactivo(APITestCase):
    URL = "/api/v1/empleados/periodos-nomina/"

    def setUp(self):
        super().setUp()
        patcher = patch(
            "apps.empleados.api.viewsets.aplicar_politica_de_aprobacion", return_value=[]
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        empleado = Empleado.objects.create(
            tipo_documento="CC",
            numero_documento="700111333",
            primer_nombre="Ana",
            primer_apellido="Lopez",
            email="ana.lopez@example.com",
            eps="EPS001",
            afp="AFP001",
            arl="ARL001",
            estado="ACTIVO",
            fecha_ingreso="2020-01-01",
        )
        Contrato.objects.create(
            empleado=empleado,
            tipo="INDEF",
            fecha_inicio="2020-01-01",
            salario_mensual=Decimal("2000000.00"),
            estado="ACTIVO",
            activo=True,
        )
        self.resolucion = ResolucionDIAN.objects.create(
            numero_resolucion="18760000002",
            prefijo="NE",
            rango_desde=1,
            rango_hasta=100000,
            fecha_resolucion="2024-01-01",
            fecha_inicio="2024-01-01",
            fecha_fin="2030-12-31",
            vigente=True,
        )

    def _periodo_con_devengo(self, mes="2024-07"):
        res = self.tpost(
            self.URL,
            data={
                "periodo_mes": mes,
                "fecha_inicio": f"{mes}-01",
                "fecha_fin": f"{mes}-30",
                "fecha_pago": f"{mes}-30",
            },
        )
        self.assertJSONResponse(res, status.HTTP_201_CREATED)
        uuid = res.data["uuid"]
        res = self.tpost(f"{self.URL}{uuid}/preliquidar/")
        self.assertJSONResponse(res, status.HTTP_200_OK)
        return uuid

    def _set_rol(self, rol):
        type(self.user).objects.filter(pk=self.user.pk).update(rol=rol)
        self.user.refresh_from_db()

    def test_un_periodo_activo_se_elimina_y_la_vista_previa_no_borra(self):
        uuid = self._periodo_con_devengo()
        previa = self.client.get(f"{self.URL}{uuid}/vista-previa-eliminacion/")
        self.assertEqual(previa.status_code, 200, previa.content)
        modelos = {r["modelo"]: r["cantidad"] for r in previa.json()["registros"]}
        self.assertEqual((modelos["empleados.PeriodoNomina"], modelos["empleados.Devengo"]), (1, 1))
        self.assertEqual(Devengo.objects.filter(periodo__uuid=uuid).count(), 1)

        res = self.client.delete(f"{self.URL}{uuid}/")
        self.assertEqual(res.status_code, status.HTTP_200_OK, res.content)
        self.assertEqual(res.json()["total"], previa.json()["total"])
        self.assertFalse(PeriodoNomina.objects.filter(uuid=uuid).exists())
        self.assertFalse(Devengo.objects.filter(periodo__uuid=uuid).exists())

    def test_un_periodo_abierto_sin_nominas_se_elimina(self):
        res = self.tpost(
            self.URL,
            data={
                "periodo_mes": "2024-09",
                "fecha_inicio": "2024-09-01",
                "fecha_fin": "2024-09-30",
                "fecha_pago": "2024-09-30",
            },
        )
        self.assertJSONResponse(res, status.HTTP_201_CREATED)
        res = self.client.delete(f"{self.URL}{res.data['uuid']}/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)

    def test_un_periodo_anulado_se_elimina_con_sus_devengos(self):
        uuid = self._periodo_con_devengo()
        res = self.tpost(f"{self.URL}{uuid}/anular/")
        self.assertJSONResponse(res, status.HTTP_200_OK)
        periodo = PeriodoNomina.objects.get(uuid=uuid)
        devengo = Devengo.objects.get(periodo=periodo)
        self.assertTrue(TransmisionNominaDIAN.objects.filter(devengo=devengo).exists())

        res = self.client.delete(f"{self.URL}{uuid}/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertFalse(PeriodoNomina.objects.filter(uuid=uuid).exists())
        self.assertFalse(Devengo.objects.filter(pk=devengo.pk).exists())
        self.assertFalse(TransmisionNominaDIAN.objects.filter(devengo_id=devengo.pk).exists())
        # el mes queda libre para crear otro periodo
        self.assertEqual(self.client.delete(f"{self.URL}{uuid}/").status_code, 404)
        self._periodo_con_devengo()

    def test_solo_el_admin_elimina(self):
        uuid = self._periodo_con_devengo()
        self.tpost(f"{self.URL}{uuid}/anular/")
        self._set_rol("OPERADOR")
        self.assertEqual(self.client.delete(f"{self.URL}{uuid}/").status_code, 403)
        self._set_rol("VISOR")
        self.assertEqual(self.client.delete(f"{self.URL}{uuid}/").status_code, 403)
        self.assertTrue(PeriodoNomina.objects.filter(uuid=uuid).exists())

    def test_documento_aceptado_por_la_dian_se_elimina_con_aviso(self):
        uuid = self._periodo_con_devengo()
        devengo = Devengo.objects.get(periodo__uuid=uuid)
        TransmisionNominaDIAN.objects.filter(devengo=devengo).update(estado_dian="ACEPTADO")
        res = self.client.delete(f"{self.URL}{uuid}/")
        self.assertEqual(res.status_code, status.HTTP_200_OK, res.content)
        self.assertTrue(any("DIAN" in aviso for aviso in res.json()["avisos"]))
        self.assertFalse(PeriodoNomina.objects.filter(uuid=uuid).exists())
