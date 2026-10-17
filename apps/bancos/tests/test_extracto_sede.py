"""
BAN-11 (.agent/AUDITORIA_FLUJO_COMPLETO.md §10, patron DT-SEDE-01): campo
`sede` FK opcional en ExtractoBancario para KPIs por sede -- mismo patron ya
usado en gastos.DocumentoSoporte.sede.
"""

from django.contrib.auth import get_user_model
from rest_framework import status

from apps.bancos.models import CuentaBancaria, ExtractoBancario
from apps.empresa.models import Sede
from tests.base import SintelTestCase

User = get_user_model()


class ExtractoBancarioSedeTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        self.cuenta = CuentaBancaria.objects.create(
            nombre="Cuenta BAN-11",
            banco="Banco Test",
            tipo="AHORROS",
            numero="BAN11-1",
        )
        self.sede = Sede.objects.create(nombre="Sede BAN-11")

    def test_crear_extracto_con_sede_de_la_misma_empresa(self):
        resp = self.api_client.post(
            "/api/v1/bancos/extractos/",
            {
                "cuenta": str(self.cuenta.uuid),
                "mes": 6,
                "anio": 2026,
                "sede": str(self.sede.uuid),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.content)
        extracto = ExtractoBancario.objects.get(uuid=resp.data["uuid"])
        self.assertEqual(extracto.sede_id, self.sede.id)

    def test_crear_extracto_sin_sede_sigue_funcionando(self):
        """Sede es opcional -- no debe romper el flujo existente sin sede."""
        resp = self.api_client.post(
            "/api/v1/bancos/extractos/",
            {"cuenta": str(self.cuenta.uuid), "mes": 8, "anio": 2026},
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.content)
        extracto = ExtractoBancario.objects.get(uuid=resp.data["uuid"])
        self.assertIsNone(extracto.sede_id)
