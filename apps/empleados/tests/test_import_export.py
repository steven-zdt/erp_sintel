"""
Tests PLAN_IMPORTAR_EXPORTAR_EMPLEADOS_EXCEL_CSV_LOOP.md (LOOP 8).

Dos capas:
- EmpleadoImportBusinessServiceTests: llama a EmpleadoImportBusinessService
  directamente (preview_batch/validate_batch/commit_batch), sin pasar por
  el router -- cubre las reglas de validacion de cada fila.
- EmpleadoImportAPIContractTests: HTTP real via el router de DRF, para
  detectar bugs de ruteo que los tests del business_service no verian --
  mismo motivo que `apps/facturas/tests/test_api_import_list_contract.py`
  (bug real ya encontrado ahi: el patron generico de detail capturaba
  literalmente "preview" como batch_uuid, devolviendo 405). El lookahead
  negativo de `import_mixin.py` se replico desde el principio aqui -- este
  archivo asegura que esa clase de bug no pase inadvertida tambien en
  empleados.
"""

import io

import openpyxl

from apps.empleados.models import Empleado, EmpleadoImportRow
from apps.empleados.services.import_batch_business_service import (
    EmpleadoImportBusinessService,
)
from apps.empresa.models import Empresa, Sede
from tests.base import APITestCase

_DEFAULT_HEADERS = (
    "Tipo Documento",
    "Numero Documento",
    "Primer Nombre",
    "Primer Apellido",
    "Email",
    "Fecha Ingreso",
    "EPS",
    "AFP",
    "ARL",
)


def _xlsx_bytes(rows, headers=_DEFAULT_HEADERS):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(list(headers))
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


class EmpleadoImportBusinessServiceTests(APITestCase):
    def setUp(self):
        super().setUp()

        self.empresa = Empresa.objects.first()

    def test_fila_valida_crea_empleado(self):
        content = _xlsx_bytes(
            [
                [
                    "CC",
                    "700000001",
                    "Ana",
                    "Perez",
                    "ana1@example.com",
                    "2026-01-15",
                    "EPS004",
                    "AFP002",
                    "ARL002",
                ]
            ]
        )
        batch, reused = EmpleadoImportBusinessService.preview_batch(
            filename="t.xlsx", content=content
        )
        self.assertFalse(reused)
        EmpleadoImportBusinessService.validate_batch(batch)
        batch.refresh_from_db()
        self.assertEqual(batch.rows_valid, 1)
        self.assertEqual(batch.rows_invalid, 0)

        EmpleadoImportBusinessService.commit_batch(batch)
        batch.refresh_from_db()
        self.assertEqual(batch.rows_created, 1)
        self.assertEqual(batch.status, "COMPLETED")
        empleado = Empleado.objects.get(numero_documento="700000001")
        self.assertEqual(empleado.estado, "ACTIVO")
        self.assertEqual(empleado.email, "ana1@example.com")

    def test_documento_duplicado_no_crashea_y_se_omite_del_commit(self):
        Empleado.objects.create(
            tipo_documento="CC",
            numero_documento="700000002",
            primer_nombre="X",
            primer_apellido="Y",
            email="dup@example.com",
            fecha_ingreso="2025-01-01",
            eps="EPS004",
            afp="AFP002",
            arl="ARL002",
        )
        content = _xlsx_bytes(
            [
                [
                    "CC",
                    "700000002",
                    "Otro",
                    "Nombre",
                    "otro@example.com",
                    "2026-01-15",
                    "EPS004",
                    "AFP002",
                    "ARL002",
                ]
            ]
        )
        batch, _ = EmpleadoImportBusinessService.preview_batch(filename="t.xlsx", content=content)
        EmpleadoImportBusinessService.validate_batch(batch)
        batch.refresh_from_db()
        self.assertEqual(batch.rows_duplicate, 1)

        row = EmpleadoImportRow.objects.get(batch=batch)
        self.assertEqual(row.status, EmpleadoImportRow.Status.DUPLICATE_ROW)

        EmpleadoImportBusinessService.commit_batch(batch)
        batch.refresh_from_db()
        self.assertEqual(batch.rows_created, 0)
        self.assertEqual(Empleado.objects.filter(numero_documento="700000002").count(), 1)

    def test_codigo_eps_invalido_marca_fila_invalida(self):
        content = _xlsx_bytes(
            [
                [
                    "CC",
                    "700000003",
                    "A",
                    "B",
                    "a3@example.com",
                    "2026-01-15",
                    "EPSXXX",
                    "AFP002",
                    "ARL002",
                ]
            ]
        )
        batch, _ = EmpleadoImportBusinessService.preview_batch(filename="t.xlsx", content=content)
        EmpleadoImportBusinessService.validate_batch(batch)
        row = EmpleadoImportRow.objects.get(batch=batch)
        self.assertEqual(row.status, EmpleadoImportRow.Status.INVALID)
        self.assertEqual(row.error_code, "eps_invalida")

    def test_sede_inexistente_marca_invalida_y_no_autocrea(self):
        headers = _DEFAULT_HEADERS + ("Sede",)
        content = _xlsx_bytes(
            [
                [
                    "CC",
                    "700000004",
                    "A",
                    "B",
                    "a4@example.com",
                    "2026-01-15",
                    "EPS004",
                    "AFP002",
                    "ARL002",
                    "Sede Fantasma",
                ]
            ],
            headers=headers,
        )
        count_before = Sede.objects.filter().count()
        batch, _ = EmpleadoImportBusinessService.preview_batch(filename="t.xlsx", content=content)
        EmpleadoImportBusinessService.validate_batch(batch)
        row = EmpleadoImportRow.objects.get(batch=batch)
        self.assertEqual(row.status, EmpleadoImportRow.Status.INVALID)
        self.assertEqual(row.error_code, "sede_invalida")
        self.assertEqual(Sede.objects.filter().count(), count_before)

    def test_fecha_ingreso_formato_dd_mm_yyyy_tambien_valida(self):
        content = _xlsx_bytes(
            [
                [
                    "CC",
                    "700000005",
                    "A",
                    "B",
                    "a5@example.com",
                    "15/01/2026",
                    "EPS004",
                    "AFP002",
                    "ARL002",
                ]
            ]
        )
        batch, _ = EmpleadoImportBusinessService.preview_batch(filename="t.xlsx", content=content)
        EmpleadoImportBusinessService.validate_batch(batch)
        row = EmpleadoImportRow.objects.get(batch=batch)
        self.assertEqual(row.status, EmpleadoImportRow.Status.VALID)
        self.assertEqual(row.normalized_data["fecha_ingreso"], "2026-01-15")

    def test_commit_parcial_tolerante_no_revierte_filas_ya_creadas(self):
        """2 filas VALID en el mismo batch -- ambas deben quedar CREATED,
        una no debe afectar a la otra (transaccion por fila, no por batch)."""
        content = _xlsx_bytes(
            [
                [
                    "CC",
                    "700000006",
                    "A",
                    "Uno",
                    "a6@example.com",
                    "2026-01-15",
                    "EPS004",
                    "AFP002",
                    "ARL002",
                ],
                [
                    "CC",
                    "700000007",
                    "B",
                    "Dos",
                    "a7@example.com",
                    "2026-01-15",
                    "EPS004",
                    "AFP002",
                    "ARL002",
                ],
            ]
        )
        batch, _ = EmpleadoImportBusinessService.preview_batch(filename="t.xlsx", content=content)
        EmpleadoImportBusinessService.validate_batch(batch)
        batch.refresh_from_db()
        self.assertEqual(batch.rows_valid, 2)

        EmpleadoImportBusinessService.commit_batch(batch)
        batch.refresh_from_db()
        self.assertEqual(batch.rows_created, 2)
        self.assertTrue(Empleado.objects.filter(numero_documento="700000006").exists())
        self.assertTrue(Empleado.objects.filter(numero_documento="700000007").exists())


class EmpleadoImportAPIContractTests(APITestCase):
    """Tests HTTP reales de los endpoints import/* a traves del router."""

    def _upload(self, content, filename="empleados_api_test.xlsx"):
        from django.core.files.uploadedfile import SimpleUploadedFile

        f = SimpleUploadedFile(
            filename,
            content,
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        return self.client.post("/api/v1/empleados/import/preview/", {"file": f})

    def test_post_preview_http_no_devuelve_404_ni_405(self):
        """
        Regresion directa de la clase de bug real ya encontrada en
        facturas: POST .../import/preview/ debe llegar a import_preview(),
        no a import_detail() (que solo acepta GET y devolveria 405, o
        interpretaria 'preview' como un batch_uuid).
        """
        content = _xlsx_bytes(
            [
                [
                    "CC",
                    "800000001",
                    "Api",
                    "Test",
                    "api1@example.com",
                    "2026-01-15",
                    "EPS004",
                    "AFP002",
                    "ARL002",
                ]
            ]
        )
        resp = self._upload(content)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIn("uuid", resp.json())
        self.assertEqual(resp.json()["rows_total"], 1)

    def test_full_http_flow_preview_validate_commit(self):
        content = _xlsx_bytes(
            [
                [
                    "CC",
                    "800000002",
                    "Api",
                    "Flujo",
                    "api2@example.com",
                    "2026-01-15",
                    "EPS004",
                    "AFP002",
                    "ARL002",
                ]
            ]
        )
        resp = self._upload(content)
        self.assertEqual(resp.status_code, 200, resp.content)
        batch_uuid = resp.json()["uuid"]

        resp = self.client.post(
            "/api/v1/empleados/import/validate/",
            data={"batch_uuid": batch_uuid},
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()["rows_valid"], 1)
        self.assertEqual(resp.json()["status"], "READY")

        resp = self.client.post(
            "/api/v1/empleados/import/commit/",
            data={"batch_uuid": batch_uuid},
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()["rows_created"], 1)
        self.assertIn(resp.json()["status"], ("COMPLETED", "PARTIAL"))

        self.assertTrue(Empleado.objects.filter(numero_documento="800000002").exists())

    def test_plantilla_devuelve_xlsx_descargable(self):
        resp = self.tget("/api/v1/empleados/import/plantilla/")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("spreadsheetml", resp["Content-Type"])
        # El contenido debe ser un xlsx real, re-parseable
        wb = openpyxl.load_workbook(io.BytesIO(resp.content))
        self.assertIn("Empleados", wb.sheetnames)

    def test_exportar_devuelve_csv_con_header_correcto(self):
        resp = self.tget("/api/v1/empleados/exportar/")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("text/csv", resp["Content-Type"])
        primera_linea = resp.content.decode("utf-8").splitlines()[0]
        self.assertIn("Numero Documento", primera_linea)
