"""
Tests HTTP (via DRF router, no el business_service directamente) para los
endpoints de "Importar Listado DIAN" (PLAN_FACTURAS_IMPORTACION_LISTADOS_DIAN
_CSV_XLS_XLSX_LOOP.md, LOOP 12 -- "Integration tests: upload -> preview/
validation/commit/matching").

Estos tests existen porque test_import_batch_business_service.py solo llama
a FacturaImportBusinessService directamente -- nunca pasa por el router de
DRF, asi que no habria detectado el bug real encontrado con Playwright en
navegador real: el patron generico de import_list_detail
("import-list/(?P<batch_uuid>[^/]+)/") se registraba ANTES que
import-list/preview/ en el resolver (orden alfabetico de @action), por lo
que POST .../import-list/preview/ devolvia 405 Method Not Allowed (el
"batch_uuid" capturaba literalmente la palabra "preview"). Corregido con un
lookahead negativo en factura_import_list_mixin.py. Este archivo asegura que
esa clase de bug no vuelva a pasar inadvertida.
"""

import csv
import io

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.facturas.models import Factura, FacturaImportBatch
from tests.base import SintelTestCase


def _csv_bytes(rows):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(
        [
            "Tipo de Documento",
            "Numero de Documento",
            "Fecha de Emision",
            "NIT Emisor",
            "Emisor",
            "NIT Receptor",
            "Receptor",
            "Importe Total",
            "Estado",
            "CUFE",
        ]
    )
    w.writerows(rows)
    return buf.getvalue().encode("utf-8")


class ImportListAPIContractTests(SintelTestCase):
    """Tests HTTP reales de los 5 endpoints import-list/* a traves del router."""

    def setUp(self):
        super().setUp()

        self.empresa = self.set_empresa(
            razon_social="SINTEL API TEST",
            nit="901123299",
            dv="1",
            direccion="Calle 123",
            telefono="3001234567",
        )

    def _upload_csv(self, rows, filename="listado_api_test.csv"):
        url = reverse("v1:factura-import-list-preview")
        content = _csv_bytes(rows)
        f = SimpleUploadedFile(filename, content, content_type="text/csv")
        return self.api_client.post(url, {"file": f}, format="multipart")

    def test_post_preview_http_does_not_404_or_405(self):
        """
        Regresion directa del bug de ruteo: POST .../import-list/preview/
        debe llegar a import_list_preview(), no a import_list_detail()
        (que solo acepta GET y devolveria 405).
        """
        resp = self._upload_csv(
            [
                [
                    "Factura Electronica",
                    "FV-API-001",
                    "15/01/2026",
                    "900111222-1",
                    "Prov API",
                    "900333444-5",
                    "Cliente API",
                    "100.000,00",
                    "Vigente",
                    "",
                ]
            ]
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertIn("uuid", resp.data)
        self.assertEqual(resp.data["status"], "PREVIEW")
        self.assertEqual(resp.data["rows_total"], 1)

    def test_preview_never_creates_factura(self):
        count_before = Factura.objects.count()
        resp = self._upload_csv(
            [
                [
                    "Factura Electronica",
                    "FV-API-002",
                    "15/01/2026",
                    "900111222-1",
                    "Prov API",
                    "900333444-5",
                    "Cliente API",
                    "100.000,00",
                    "Vigente",
                    "",
                ]
            ]
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(Factura.objects.count(), count_before)

    def test_full_http_flow_preview_validate_commit(self):
        """Flujo completo via HTTP real: preview -> validate -> commit -> Factura pendiente creada."""
        resp = self._upload_csv(
            [
                [
                    "Factura Electronica",
                    "FV-API-003",
                    "15/01/2026",
                    "901123299-1",
                    "SINTEL",
                    "900333444-5",
                    "Cliente API Flujo",
                    "595.000,00",
                    "Vigente",
                    "",
                ]
            ]
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        batch_uuid = resp.data["uuid"]

        validate_url = reverse("v1:factura-import-list-validate")
        resp = self.api_client.post(validate_url, {"batch_uuid": batch_uuid}, format="json")
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["status"], "READY")
        self.assertEqual(resp.data["rows_valid"], 1)

        commit_url = reverse("v1:factura-import-list-commit")
        resp = self.api_client.post(commit_url, {"batch_uuid": batch_uuid}, format="json")
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertIn(resp.data["status"], ("COMPLETED", "PARTIAL"))
        self.assertEqual(resp.data["rows_created"], 1)

        factura = Factura.objects.get(numero="FV-API-003")
        self.assertEqual(factura.source_system, Factura.SourceSystem.DIAN_LISTADO)
        self.assertFalse(hasattr(factura, "anexos") and factura.anexos.ubl_xml)
        self.assertEqual(factura.items.count(), 0)

    def test_get_detail_and_rows_endpoints(self):
        resp = self._upload_csv(
            [
                [
                    "Factura Electronica",
                    "FV-API-004",
                    "15/01/2026",
                    "900111222-1",
                    "Prov API",
                    "900333444-5",
                    "Cliente API",
                    "100.000,00",
                    "Vigente",
                    "",
                ]
            ]
        )
        batch_uuid = resp.data["uuid"]

        detail_url = reverse("v1:factura-import-list-detail", kwargs={"batch_uuid": batch_uuid})
        resp = self.api_client.get(detail_url)
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["uuid"], batch_uuid)

        rows_url = reverse("v1:factura-import-list-rows", kwargs={"batch_uuid": batch_uuid})
        resp = self.api_client.get(rows_url)
        self.assertEqual(resp.status_code, 200, resp.data)
        results = resp.data.get("results", resp.data)
        self.assertEqual(len(results), 1)

    def test_detail_unknown_uuid_returns_404_not_405(self):
        """El lookahead no debe romper el caso real de un UUID que no existe."""
        detail_url = reverse(
            "v1:factura-import-list-detail",
            kwargs={"batch_uuid": "00000000-0000-0000-0000-000000000000"},
        )
        resp = self.api_client.get(detail_url)
        self.assertEqual(resp.status_code, 404)

    def test_batch_uuid_inexistente_no_es_visible(self):
        """LOOP 10: un batch_uuid inexistente nunca es visible (en el CRM ademas
        se verificaba que el batch quedara ligado a la empresa del tenant)."""
        resp = self._upload_csv(
            [
                [
                    "Factura Electronica",
                    "FV-API-005",
                    "15/01/2026",
                    "900111222-1",
                    "Prov API",
                    "900333444-5",
                    "Cliente API",
                    "100.000,00",
                    "Vigente",
                    "",
                ]
            ]
        )
        batch_uuid = resp.data["uuid"]

        self.assertTrue(FacturaImportBatch.objects.filter(uuid=batch_uuid).exists())

        detail_url = reverse(
            "v1:factura-import-list-detail",
            kwargs={"batch_uuid": "11111111-1111-1111-1111-111111111111"},
        )
        resp = self.api_client.get(detail_url)
        self.assertEqual(resp.status_code, 404, resp.data)
