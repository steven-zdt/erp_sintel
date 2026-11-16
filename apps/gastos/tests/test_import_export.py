"""
Tests PLAN_IMPORTAR_EXPORTAR_GASTOS_EXCEL_CSV_LOOP.md.

Mismo mirror que apps/empleados/tests/test_import_export.py /
apps/proveedores/tests/test_import_export.py. A diferencia de esos
dos, el commit real pasa por `GastoBusinessService.procesar_gasto()`
completo (consecutivo DIAN + retenciones + Pull Model Contabilidad) -- los
tests crean su propio Proveedor y ResolucionDIAN reales para no depender
de fixtures externas.
"""

import io

import openpyxl

from apps.gastos.models import DocumentoSoporte, GastoImportRow, ResolucionDIAN
from apps.gastos.services.import_batch_business_service import GastoImportBusinessService
from apps.proveedores.models import Proveedor
from tests.base import APITestCase

_DEFAULT_HEADERS = ("Proveedor NIT", "Fecha", "Subtotal")


def _xlsx_bytes(rows, headers=_DEFAULT_HEADERS):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(list(headers))
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


class GastoImportBusinessServiceTests(APITestCase):
    def setUp(self):
        super().setUp()

        self.proveedor = Proveedor.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento="900600001",
            razon_social="Proveedor Gastos Test SAS",
        )
        import datetime

        self.resolucion = ResolucionDIAN.objects.create(
            numero_resolucion="RES-TEST-001",
            rango_desde=1,
            rango_hasta=1000,
            fecha_resolucion=datetime.date(2026, 1, 1),
            fecha_fin=datetime.date(2030, 1, 1),
            prefijo="DS",
            vigente=True,
        )

    def test_fila_valida_crea_documento_soporte_con_consecutivo_y_total(self):
        content = _xlsx_bytes([[self.proveedor.numero_documento, "2026-01-15", "100000"]])
        batch, reused = GastoImportBusinessService.preview_batch(filename="t.xlsx", content=content)
        self.assertFalse(reused)
        GastoImportBusinessService.validate_batch(batch)
        batch.refresh_from_db()
        self.assertEqual(batch.rows_valid, 1)

        GastoImportBusinessService.commit_batch(batch)
        batch.refresh_from_db()
        self.assertEqual(batch.rows_created, 1)
        documento = DocumentoSoporte.objects.get(
            proveedor=self.proveedor, resolucion_dian=self.resolucion
        )
        self.assertIsNotNone(documento.consecutivo)
        self.assertEqual(documento.subtotal, 100000)
        self.assertIsNotNone(documento.total)

    def test_proveedor_inexistente_marca_fila_invalida_sin_autocrear(self):
        content = _xlsx_bytes([["999999999", "2026-01-15", "50000"]])
        count_before = Proveedor.objects.all().count()
        batch, _ = GastoImportBusinessService.preview_batch(filename="t.xlsx", content=content)
        GastoImportBusinessService.validate_batch(batch)
        row = GastoImportRow.objects.get(batch=batch)
        self.assertEqual(row.status, GastoImportRow.Status.INVALID)
        self.assertEqual(row.error_code, "proveedor_invalido")
        self.assertEqual(Proveedor.objects.all().count(), count_before)

    def test_categoria_contable_invalida_marca_fila_invalida(self):
        headers = _DEFAULT_HEADERS + ("Categoria Contable",)
        content = _xlsx_bytes(
            [[self.proveedor.numero_documento, "2026-01-15", "50000", "NO_EXISTE"]], headers=headers
        )
        batch, _ = GastoImportBusinessService.preview_batch(filename="t.xlsx", content=content)
        GastoImportBusinessService.validate_batch(batch)
        row = GastoImportRow.objects.get(batch=batch)
        self.assertEqual(row.status, GastoImportRow.Status.INVALID)
        self.assertEqual(row.error_code, "categoria_contable_invalida")

    def test_posible_duplicado_no_crashea_y_se_omite_del_commit(self):
        headers = _DEFAULT_HEADERS + ("Numero Documento Proveedor",)
        DocumentoSoporte.objects.create(
            resolucion_dian=self.resolucion,
            consecutivo=1,
            proveedor=self.proveedor,
            numero_documento_proveedor="FV-DUP-1",
            fecha="2026-01-15",
            subtotal=10000,
            total=10000,
        )
        content = _xlsx_bytes(
            [[self.proveedor.numero_documento, "2026-01-15", "10000", "FV-DUP-1"]], headers=headers
        )
        batch, _ = GastoImportBusinessService.preview_batch(filename="t.xlsx", content=content)
        GastoImportBusinessService.validate_batch(batch)
        batch.refresh_from_db()
        self.assertEqual(batch.rows_duplicate, 1)

        GastoImportBusinessService.commit_batch(batch)
        batch.refresh_from_db()
        self.assertEqual(batch.rows_created, 0)

    def test_sin_resolucion_vigente_marca_fila_invalida(self):
        self.resolucion.vigente = False
        self.resolucion.save(update_fields=["vigente"])
        content = _xlsx_bytes([[self.proveedor.numero_documento, "2026-01-15", "50000"]])
        batch, _ = GastoImportBusinessService.preview_batch(filename="t.xlsx", content=content)
        GastoImportBusinessService.validate_batch(batch)
        row = GastoImportRow.objects.get(batch=batch)
        self.assertEqual(row.status, GastoImportRow.Status.INVALID)
        self.assertEqual(row.error_code, "resolucion_ambigua")


class GastoImportAPIContractTests(APITestCase):
    """Tests HTTP reales de los endpoints import/* a traves del router."""

    def setUp(self):
        super().setUp()

        self.proveedor = Proveedor.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento="900600002",
            razon_social="Proveedor API Test SAS",
        )
        import datetime

        ResolucionDIAN.objects.create(
            numero_resolucion="RES-API-001",
            rango_desde=1,
            rango_hasta=1000,
            fecha_resolucion=datetime.date(2026, 1, 1),
            fecha_fin=datetime.date(2030, 1, 1),
            prefijo="DS",
            vigente=True,
        )

    def _upload(self, content, filename="gastos_api_test.xlsx"):
        from django.core.files.uploadedfile import SimpleUploadedFile

        f = SimpleUploadedFile(
            filename,
            content,
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        kwargs = {}
        if getattr(self, "jwt_token", None):
            kwargs["HTTP_AUTHORIZATION"] = f"Bearer {self.jwt_token}"
        return self.client.post("/api/v1/gastos/import/preview/", {"file": f}, **kwargs)

    def test_post_preview_http_no_devuelve_404_ni_405(self):
        content = _xlsx_bytes([[self.proveedor.numero_documento, "2026-01-15", "75000"]])
        resp = self._upload(content)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIn("uuid", resp.json())
        self.assertEqual(resp.json()["rows_total"], 1)

    def test_full_http_flow_preview_validate_commit(self):
        content = _xlsx_bytes([[self.proveedor.numero_documento, "2026-01-15", "75000"]])
        resp = self._upload(content)
        self.assertEqual(resp.status_code, 200, resp.content)
        batch_uuid = resp.json()["uuid"]

        kwargs = {}
        if getattr(self, "jwt_token", None):
            kwargs["HTTP_AUTHORIZATION"] = f"Bearer {self.jwt_token}"

        resp = self.client.post(
            "/api/v1/gastos/import/validate/",
            data={"batch_uuid": batch_uuid},
            content_type="application/json",
            **kwargs,
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()["rows_valid"], 1)
        self.assertEqual(resp.json()["status"], "READY")

        resp = self.client.post(
            "/api/v1/gastos/import/commit/",
            data={"batch_uuid": batch_uuid},
            content_type="application/json",
            **kwargs,
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()["rows_created"], 1)
        self.assertIn(resp.json()["status"], ("COMPLETED", "PARTIAL"))

    def test_plantilla_devuelve_xlsx_descargable_y_no_cae_en_detail(self):
        """
        Regresion directa del bug real encontrado en el equivalente de
        Empleados: GET .../import/plantilla/ NO debe caer en
        import_detail().
        """
        resp = self.tget("/api/v1/gastos/import/plantilla/")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("spreadsheetml", resp["Content-Type"])
        wb = openpyxl.load_workbook(io.BytesIO(resp.content))
        self.assertIn("Gastos", wb.sheetnames)

    def test_exportar_devuelve_csv_con_header_correcto(self):
        resp = self.tget("/api/v1/gastos/exportar/")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("text/csv", resp["Content-Type"])
        primera_linea = resp.content.decode("utf-8").splitlines()[0]
        self.assertIn("Consecutivo", primera_linea)

    def _consecutivos_exportados(self, url):
        resp = self.tget(url)
        self.assertEqual(resp.status_code, 200)
        filas = resp.content.decode("utf-8").splitlines()[1:]  # sin encabezado
        return {f.split(",")[0] for f in filas if f.strip()}

    def test_exportar_respeta_el_ejercicio_activo(self):
        """El archivo descargado = la lista en pantalla: respeta el periodo de trabajo."""
        import datetime
        from decimal import Decimal

        from django.test import override_settings

        resolucion = ResolucionDIAN.objects.first()
        DocumentoSoporte.objects.create(
            proveedor=self.proveedor, resolucion_dian=resolucion,
            consecutivo=25, fecha=datetime.date(2025, 6, 10),
            subtotal=Decimal("1000"), total=Decimal("1000"),
        )  # fmt: skip
        DocumentoSoporte.objects.create(
            proveedor=self.proveedor, resolucion_dian=resolucion,
            consecutivo=26, fecha=datetime.date(2026, 6, 10),
            subtotal=Decimal("2000"), total=Decimal("2000"),
        )  # fmt: skip

        base = "/api/v1/gastos/exportar/"
        with override_settings(EJERCICIO_FILTRAR_LISTADOS=True):
            self.assertEqual(self._consecutivos_exportados(f"{base}?ejercicio=2025"), {"25"})
            self.assertEqual(self._consecutivos_exportados(f"{base}?ejercicio=2026"), {"26"})
            self.assertEqual(
                self._consecutivos_exportados(f"{base}?ejercicio=todos"), {"25", "26"}
            )
