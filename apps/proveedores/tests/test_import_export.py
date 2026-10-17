"""
Tests PLAN_IMPORTAR_EXPORTAR_PROVEEDORES_EXCEL_CSV_LOOP.md.

Mismo mirror que apps/empleados/tests/test_import_export.py. Dos
capas: business_service directo + contrato HTTP real (este ultimo es el
que de verdad detecta bugs de ruteo -- la razon por la que
`import/plantilla/` debe estar cubierto explicitamente aqui, dado el bug
real ya encontrado una vez en el equivalente de Empleados).
"""

import io

import openpyxl
from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.proveedores.models import Proveedor, ProveedorImportRow
from apps.proveedores.services.import_batch_business_service import (
    ProveedorImportBusinessService,
)

_DEFAULT_HEADERS = ("Tipo Documento", "Numero Documento", "Razon Social")


class _AdminTestCase(TestCase):
    """Usuario rol ADMIN con sesion iniciada (reemplaza TenantAPITestCase)."""

    def setUp(self):
        super().setUp()
        self.user = get_user_model().objects.create_user(
            email="admin-import@sintel.co", password="x-Clave-123", rol="ADMIN"
        )
        self.client.force_login(self.user)

    def tget(self, url):
        return self.client.get(url)

def _xlsx_bytes(rows, headers=_DEFAULT_HEADERS):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(list(headers))
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


class ProveedorImportBusinessServiceTests(_AdminTestCase):
    def test_fila_valida_crea_proveedor_sin_representante(self):
        content = _xlsx_bytes([["NIT", "900700001", "Proveedor Uno SAS"]])
        batch, reused = ProveedorImportBusinessService.preview_batch(
            filename="t.xlsx", content=content
        )
        self.assertFalse(reused)
        ProveedorImportBusinessService.validate_batch(batch)
        batch.refresh_from_db()
        self.assertEqual(batch.rows_valid, 1)

        ProveedorImportBusinessService.commit_batch(batch)
        batch.refresh_from_db()
        self.assertEqual(batch.rows_created, 1)
        self.assertEqual(batch.status, "COMPLETED")
        proveedor = Proveedor.objects.get(numero_documento="900700001")
        self.assertEqual(proveedor.razon_social, "Proveedor Uno SAS")
        self.assertTrue(proveedor.activo)
        self.assertFalse(proveedor.representantes.exists())

    def test_documento_duplicado_no_crashea_y_se_omite_del_commit(self):
        Proveedor.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento="900700002",
            razon_social="Ya Existe SAS",
        )
        content = _xlsx_bytes([["NIT", "900700002", "Otro Nombre SAS"]])
        batch, _ = ProveedorImportBusinessService.preview_batch(
            filename="t.xlsx", content=content
        )
        ProveedorImportBusinessService.validate_batch(batch)
        batch.refresh_from_db()
        self.assertEqual(batch.rows_duplicate, 1)
        row = ProveedorImportRow.objects.get(batch=batch)
        self.assertEqual(row.status, ProveedorImportRow.Status.DUPLICATE_ROW)

        ProveedorImportBusinessService.commit_batch(batch)
        batch.refresh_from_db()
        self.assertEqual(batch.rows_created, 0)
        self.assertEqual(Proveedor.objects.filter(numero_documento="900700002").count(), 1)

    def test_regimen_tributario_invalido_marca_fila_invalida(self):
        headers = _DEFAULT_HEADERS + ("Regimen Tributario",)
        content = _xlsx_bytes(
            [["NIT", "900700003", "Regimen Malo SAS", "NO_EXISTE"]], headers=headers
        )
        batch, _ = ProveedorImportBusinessService.preview_batch(
            filename="t.xlsx", content=content
        )
        ProveedorImportBusinessService.validate_batch(batch)
        row = ProveedorImportRow.objects.get(batch=batch)
        self.assertEqual(row.status, ProveedorImportRow.Status.INVALID)
        self.assertEqual(row.error_code, "regimen_tributario_invalido")

    def test_campos_obligatorios_faltantes(self):
        content = _xlsx_bytes([["NIT", "", "Sin Documento SAS"]])
        batch, _ = ProveedorImportBusinessService.preview_batch(
            filename="t.xlsx", content=content
        )
        ProveedorImportBusinessService.validate_batch(batch)
        row = ProveedorImportRow.objects.get(batch=batch)
        self.assertEqual(row.status, ProveedorImportRow.Status.INVALID)
        self.assertEqual(row.error_code, "campos_faltantes")
        self.assertIn("Numero Documento", row.error_message)

    def test_commit_parcial_tolerante_no_revierte_filas_ya_creadas(self):
        content = _xlsx_bytes(
            [
                ["NIT", "900700006", "Proveedor Seis SAS"],
                ["NIT", "900700007", "Proveedor Siete SAS"],
            ]
        )
        batch, _ = ProveedorImportBusinessService.preview_batch(
            filename="t.xlsx", content=content
        )
        ProveedorImportBusinessService.validate_batch(batch)
        batch.refresh_from_db()
        self.assertEqual(batch.rows_valid, 2)

        ProveedorImportBusinessService.commit_batch(batch)
        batch.refresh_from_db()
        self.assertEqual(batch.rows_created, 2)
        self.assertTrue(Proveedor.objects.filter(numero_documento="900700006").exists())
        self.assertTrue(Proveedor.objects.filter(numero_documento="900700007").exists())


class ProveedorImportAPIContractTests(_AdminTestCase):
    """Tests HTTP reales de los endpoints import/* a traves del router."""

    def _upload(self, content, filename="proveedores_api_test.xlsx"):
        from django.core.files.uploadedfile import SimpleUploadedFile

        f = SimpleUploadedFile(
            filename, content, content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        return self.client.post("/api/v1/proveedores/import/preview/", {"file": f})

    def test_post_preview_http_no_devuelve_404_ni_405(self):
        content = _xlsx_bytes([["NIT", "900800001", "Api Test SAS"]])
        resp = self._upload(content)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIn("uuid", resp.json())
        self.assertEqual(resp.json()["rows_total"], 1)

    def test_full_http_flow_preview_validate_commit(self):
        content = _xlsx_bytes([["NIT", "900800002", "Api Flujo SAS"]])
        resp = self._upload(content)
        self.assertEqual(resp.status_code, 200, resp.content)
        batch_uuid = resp.json()["uuid"]

        resp = self.client.post(
            "/api/v1/proveedores/import/validate/",
            data={"batch_uuid": batch_uuid},
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()["rows_valid"], 1)
        self.assertEqual(resp.json()["status"], "READY")

        resp = self.client.post(
            "/api/v1/proveedores/import/commit/",
            data={"batch_uuid": batch_uuid},
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()["rows_created"], 1)
        self.assertIn(resp.json()["status"], ("COMPLETED", "PARTIAL"))

        self.assertTrue(Proveedor.objects.filter(numero_documento="900800002").exists())

    def test_plantilla_devuelve_xlsx_descargable_y_no_cae_en_detail(self):
        """
        Regresion directa del bug real encontrado en el equivalente de
        Empleados: GET .../import/plantilla/ NO debe caer en
        import_detail() (que interpretaria "plantilla" como batch_uuid y
        devolveria 404 en vez del archivo).
        """
        resp = self.tget("/api/v1/proveedores/import/plantilla/")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("spreadsheetml", resp["Content-Type"])
        wb = openpyxl.load_workbook(io.BytesIO(resp.content))
        self.assertIn("Proveedores", wb.sheetnames)

    def test_exportar_devuelve_csv_con_header_correcto(self):
        resp = self.tget("/api/v1/proveedores/exportar/")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("text/csv", resp["Content-Type"])
        primera_linea = resp.content.decode("utf-8").splitlines()[0]
        self.assertIn("Numero Documento", primera_linea)
