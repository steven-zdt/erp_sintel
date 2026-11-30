from decimal import Decimal

from django.test import override_settings
from rest_framework import status

from apps.empleados.models import Contrato, Devengo, Empleado
from tests.base import APITestCase


@override_settings(ALLOWED_HOSTS=["*"])
class TestEmpleadoDeleteRecreate(APITestCase):
    def setUp(self):
        super().setUp()
        self.url_list = "/api/v1/empleados/"
        self.valid_payload = {
            "tipo_documento": "CC",
            "numero_documento": "1234567890",
            "primer_nombre": "Juan",
            "primer_apellido": "Perez",
            "email": "juan.perez@example.com",
            "eps": "EPS001",
            "afp": "AFP001",
            "arl": "ARL001",
            "nivel_riesgo_arl": "I",
            "fecha_ingreso": "2023-01-01",
            "estado": "ACTIVO",
        }

    def test_delete_and_recreate_empleado(self):
        res_post = self.tpost(self.url_list, data=self.valid_payload)
        self.assertJSONResponse(res_post, status.HTTP_201_CREATED)
        empleado = Empleado.objects.get(uuid=res_post.data["uuid"])
        contrato = Contrato.objects.create(
            empleado=empleado,
            tipo="INDEF",
            fecha_inicio="2023-01-01",
            salario_mensual=Decimal("2000000.00"),
            estado="ACTIVO",
            activo=True,
        )
        Devengo.objects.create(
            empleado=empleado,
            contrato=contrato,
            periodo_mes="2023-12",
            fecha_pago="2023-12-30",
            salario_base=Decimal("2000000.00"),
            salud_empleado=Decimal("80000.00"),
            pension_empleado=Decimal("80000.00"),
            neto_pagar=Decimal("1840000.00"),
        )

        # ACTIVO, con contrato y nomina: se borra todo (decision del usuario 2026-11-30)
        res = self.tdelete(f"{self.url_list}{empleado.uuid}/")
        self.assertJSONResponse(res, status.HTTP_200_OK)
        self.assertEqual(
            (Empleado.objects.count(), Contrato.objects.count(), Devengo.objects.count()), (0, 0, 0)
        )

        res = self.tpost(self.url_list, data=self.valid_payload)
        self.assertJSONResponse(res, status.HTTP_201_CREATED)
