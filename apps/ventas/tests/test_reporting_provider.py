"""
VentasReportProvider -- regresion real (mision Reporting Hub, FASE 33/34).

Prueba con datos reales (no mocks) que:
1. El provider queda registrado en el ReportRegistry real via
   VentasConfig.ready() -- sin re-registrar nada aqui.
2. ReportQueryEngine.execute() contra una Venta real produce agregados
   correctos.
(Los tests de alcance SEDE del perfil del CRM no aplican: el Perfil del ERP
no tiene alcance organizacional, decision D2.)
"""

from rest_framework.test import APIRequestFactory
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.tokens import RefreshToken

from apps.clientes.models import Cliente
from apps.ventas.models import Venta
from services.reporting.contracts import ReportRequest
from services.reporting.query_engine import ReportQueryEngine
from services.reporting.registry import registry
from tests.base import SintelTestCase


class VentasReportProviderTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        self.cliente = Cliente.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento="RPT-1",
            razon_social="Cliente Reporting",
            regimen_tributario="ORDINARIO",
        )
        Venta.objects.create(
            cliente=self.cliente,
            fecha_emision="2026-06-01",
            estado="BORRADOR",
            numero_factura="RPT-V-1",
            subtotal="100.00",
            impuestos="19.00",
            total_neto="119.00",
        )
        Venta.objects.create(
            cliente=self.cliente,
            fecha_emision="2026-06-02",
            estado="BORRADOR",
            numero_factura="RPT-V-2",
            subtotal="200.00",
            impuestos="38.00",
            total_neto="238.00",
        )

    def _authenticated_request(self):
        factory = APIRequestFactory()
        token = str(RefreshToken.for_user(self.user).access_token)
        request = factory.post("/", HTTP_AUTHORIZATION=f"Bearer {token}")
        request.user, _ = JWTAuthentication().authenticate(request)
        return request

    def test_provider_queda_registrado_via_appconfig_ready(self):
        """No re-registra nada -- confirma que VentasConfig.ready() ya lo hizo."""
        dataset = registry.get_dataset("ventas.resumen")
        self.assertIsNotNone(dataset)
        self.assertEqual(dataset.owner_app, "ventas")
        self.assertIsNotNone(registry.get_provider("ventas.resumen"))

    def test_query_real_agrega_correctamente(self):
        request = self._authenticated_request()
        report_request = ReportRequest(
            dataset_id="ventas.resumen",
            group_by=("estado",),
            measures=("cantidad_ventas", "subtotal", "impuestos", "total"),
        )
        result = ReportQueryEngine().execute(report_request, request)

        self.assertEqual(len(result.rows), 1)
        row = result.rows[0]
        self.assertEqual(row["estado"], "BORRADOR")
        self.assertEqual(row["cantidad_ventas"], 2)
        self.assertEqual(row["subtotal"], 300.0)
        self.assertEqual(row["impuestos"], 57.0)
        self.assertEqual(row["total"], 357.0)
        self.assertEqual(result.totals["total"], 357.0)


