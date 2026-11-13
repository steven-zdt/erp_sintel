"""
Tests de FacturaImportBusinessService (PLAN_FACTURAS_IMPORTACION_LISTADOS_DIAN
LOOPs 5-8): preview/validate/commit sobre datos reales de tenant.

Mismo patron que test_api_upload_ubl_contract.py (SintelTenantTestCase real,
no mocks de DB).
"""

import csv
import io

from apps.facturas.models import (
    Factura,
    FacturaImportBatch,
    FacturaImportRow,
)
from apps.facturas.services.import_batch_business_service import (
    FacturaImportBusinessService,
    FacturaImportError,
)
from tests.base import SintelTestCase

HEADERS = [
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


def _csv_bytes(rows: list[list[str]]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(HEADERS)
    for row in rows:
        writer.writerow(row)
    return buf.getvalue().encode("utf-8")


class ImportBatchBusinessServiceTests(SintelTestCase):
    def setUp(self):
        super().setUp()

        self.empresa = self.set_empresa(
            razon_social="SINTEL",
            nit="901123299",
            dv="1",
            direccion="Calle 123",
        )

    # ── preview_batch ──────────────────────────────────────────────────

    def test_preview_creates_batch_and_rows_without_creating_factura(self):
        content = _csv_bytes(
            [
                [
                    "Factura Electronica",
                    "FV-9001",
                    "15/01/2026",
                    "901123299",
                    "SINTEL",
                    "900298074",
                    "CLIENTE SAS",
                    "1.500.000,00",
                    "Aceptado",
                    "cufe-9001",
                ]
            ]
        )
        batch, reused = FacturaImportBusinessService.preview_batch(
            filename="listado.csv",
            content=content,
            max_rows=1000,
        )
        self.assertFalse(reused)
        self.assertEqual(batch.status, FacturaImportBatch.Status.PREVIEW)
        self.assertEqual(batch.rows_total, 1)
        self.assertEqual(FacturaImportRow.objects.filter(batch=batch).count(), 1)
        self.assertFalse(Factura.objects.filter(numero="FV-9001").exists())

    def test_preview_same_file_twice_reuses_batch_loop8(self):
        """LOOP 8: el mismo archivo (mismo sha256) no crea un segundo expediente."""
        content = _csv_bytes(
            [
                [
                    "FE",
                    "FV-9002",
                    "15/01/2026",
                    "901123299",
                    "SINTEL",
                    "900298074",
                    "CLIENTE",
                    "100000",
                    "Aceptado",
                    "cufe-9002",
                ]
            ]
        )

        batch1, reused1 = FacturaImportBusinessService.preview_batch(
            filename="a.csv", content=content, max_rows=1000
        )
        batch2, reused2 = FacturaImportBusinessService.preview_batch(
            filename="b.csv", content=content, max_rows=1000
        )

        self.assertFalse(reused1)
        self.assertTrue(reused2)
        self.assertEqual(batch1.id, batch2.id)
        self.assertEqual(FacturaImportBatch.objects.all().count(), 1)
        self.assertEqual(FacturaImportRow.objects.filter(batch=batch1).count(), 1)

    # ── validate_batch (matching, LOOP 6) ─────────────────────────────

    def test_validate_cufe_exact_match(self):
        factura = Factura.objects.create(
            numero="FV-EXIST-001",
            consecutivo=1,
            fecha_emision="2026-01-15T00:00:00-05:00",
            emisor_nit="901123299",
            emisor_razon_social="SINTEL",
            receptor_nit="900298074",
            receptor_razon_social="CLIENTE",
            naturaleza=Factura.Naturaleza.VENTA,
            subtotal=100000,
            impuestos=0,
            total=100000,
            cufe="cufe-exacto-001",
        )
        content = _csv_bytes(
            [
                [
                    "FE",
                    "FV-EXIST-001",
                    "15/01/2026",
                    "901123299",
                    "SINTEL",
                    "900298074",
                    "CLIENTE",
                    "100000",
                    "Aceptado",
                    "cufe-exacto-001",
                ]
            ]
        )
        batch, _ = FacturaImportBusinessService.preview_batch(
            filename="x.csv", content=content, max_rows=1000
        )
        FacturaImportBusinessService.validate_batch(batch)

        row = FacturaImportRow.objects.get(batch=batch)
        self.assertEqual(row.status, FacturaImportRow.Status.MATCH_EXACT)
        self.assertEqual(row.matched_factura_id, factura.id)

        batch.refresh_from_db()
        self.assertEqual(batch.rows_matched, 1)
        self.assertEqual(batch.rows_valid, 1)

    def test_validate_new_pending_document_with_minimum_evidence(self):
        content = _csv_bytes(
            [
                [
                    "FE",
                    "FV-NEW-001",
                    "15/01/2026",
                    "901123299",
                    "SINTEL",
                    "900298074",
                    "CLIENTE",
                    "250000",
                    "Aceptado",
                    "",
                ]
            ]
        )
        batch, _ = FacturaImportBusinessService.preview_batch(
            filename="x.csv", content=content, max_rows=1000
        )
        FacturaImportBusinessService.validate_batch(batch)

        row = FacturaImportRow.objects.get(batch=batch)
        self.assertEqual(row.status, FacturaImportRow.Status.NEW_PENDING_DOCUMENT)
        self.assertIsNone(row.matched_factura_id)

    def test_validate_invalid_row_without_minimum_evidence(self):
        """Sin numero, sin NIT, sin CUFE -- no hay nada que matchear ni crear."""
        content = _csv_bytes([["FE", "", "15/01/2026", "", "", "", "", "100000", "", ""]])
        batch, _ = FacturaImportBusinessService.preview_batch(
            filename="x.csv", content=content, max_rows=1000
        )
        FacturaImportBusinessService.validate_batch(batch)

        row = FacturaImportRow.objects.get(batch=batch)
        self.assertEqual(row.status, FacturaImportRow.Status.INVALID)

        batch.refresh_from_db()
        self.assertEqual(batch.rows_invalid, 1)

    def test_validate_requires_review_when_numero_matches_but_nit_does_not(self):
        Factura.objects.create(
            numero="FV-CONFLICT-001",
            consecutivo=1,
            fecha_emision="2026-01-15T00:00:00-05:00",
            emisor_nit="901123299",
            emisor_razon_social="SINTEL",
            receptor_nit="900298074",
            receptor_razon_social="CLIENTE",
            naturaleza=Factura.Naturaleza.VENTA,
            subtotal=100000,
            impuestos=0,
            total=100000,
        )
        # Mismo numero, pero NIT emisor distinto al que realmente tiene la factura.
        content = _csv_bytes(
            [
                [
                    "FE",
                    "FV-CONFLICT-001",
                    "15/01/2026",
                    "999999999",
                    "OTRO",
                    "888888888",
                    "OTRO2",
                    "100000",
                    "Aceptado",
                    "",
                ]
            ]
        )
        batch, _ = FacturaImportBusinessService.preview_batch(
            filename="x.csv", content=content, max_rows=1000
        )
        FacturaImportBusinessService.validate_batch(batch)

        row = FacturaImportRow.objects.get(batch=batch)
        self.assertEqual(row.status, FacturaImportRow.Status.REQUIRES_REVIEW)

    def test_validate_duplicate_row_within_same_batch(self):
        content = _csv_bytes(
            [
                [
                    "FE",
                    "FV-DUP-001",
                    "15/01/2026",
                    "901123299",
                    "SINTEL",
                    "900298074",
                    "CLIENTE",
                    "100000",
                    "Aceptado",
                    "cufe-dup-001",
                ],
                [
                    "FE",
                    "FV-DUP-001",
                    "15/01/2026",
                    "901123299",
                    "SINTEL",
                    "900298074",
                    "CLIENTE",
                    "100000",
                    "Aceptado",
                    "cufe-dup-001",
                ],
            ]
        )
        batch, _ = FacturaImportBusinessService.preview_batch(
            filename="x.csv", content=content, max_rows=1000
        )
        FacturaImportBusinessService.validate_batch(batch)

        rows = list(FacturaImportRow.objects.filter(batch=batch).order_by("row_number"))
        self.assertEqual(rows[0].status, FacturaImportRow.Status.NEW_PENDING_DOCUMENT)
        self.assertEqual(rows[1].status, FacturaImportRow.Status.DUPLICATE_ROW)

        batch.refresh_from_db()
        self.assertEqual(batch.rows_duplicate, 1)

    def test_validate_duplicate_row_across_batches_after_commit(self):
        """Fila ya CREATED en un batch anterior -> el mismo CUFE en OTRO archivo (distinto
        sha256, por eso NO se reusa el batch) se marca DUPLICATE_ROW, no se crea 2 veces."""
        content1 = _csv_bytes(
            [
                [
                    "FE",
                    "FV-CROSS-001",
                    "15/01/2026",
                    "901123299",
                    "SINTEL",
                    "900298074",
                    "CLIENTE",
                    "100000",
                    "Aceptado",
                    "cufe-cross-001",
                ]
            ]
        )
        batch1, _ = FacturaImportBusinessService.preview_batch(
            filename="x.csv", content=content1, max_rows=1000
        )
        FacturaImportBusinessService.validate_batch(batch1)
        FacturaImportBusinessService.commit_batch(batch1)
        self.assertTrue(Factura.objects.filter(numero="FV-CROSS-001").exists())

        # Mismo CUFE, pero archivo distinto (fila extra) -> sha256 distinto,
        # asi que preview_batch() SI crea un batch nuevo (no lo reusa).
        content2 = _csv_bytes(
            [
                [
                    "FE",
                    "FV-CROSS-001",
                    "15/01/2026",
                    "901123299",
                    "SINTEL",
                    "900298074",
                    "CLIENTE",
                    "100000",
                    "Aceptado",
                    "cufe-cross-001",
                ],
                [
                    "FE",
                    "FV-CROSS-002",
                    "16/01/2026",
                    "901123299",
                    "SINTEL",
                    "900298074",
                    "CLIENTE",
                    "50000",
                    "Aceptado",
                    "cufe-cross-002",
                ],
            ]
        )
        batch2, reused = FacturaImportBusinessService.preview_batch(
            filename="y.csv", content=content2, max_rows=1000
        )
        self.assertFalse(reused)
        self.assertNotEqual(batch1.id, batch2.id)

        FacturaImportBusinessService.validate_batch(batch2)
        rows = {
            r.normalized_data["document_number"]: r
            for r in FacturaImportRow.objects.filter(batch=batch2)
        }
        self.assertEqual(rows["FV-CROSS-001"].status, FacturaImportRow.Status.DUPLICATE_ROW)
        self.assertEqual(rows["FV-CROSS-002"].status, FacturaImportRow.Status.NEW_PENDING_DOCUMENT)

        FacturaImportBusinessService.commit_batch(batch2)
        # La fila duplicada NUNCA debio intentar crear una segunda Factura FV-CROSS-001.
        self.assertEqual(Factura.objects.filter(numero="FV-CROSS-001").count(), 1)
        self.assertTrue(Factura.objects.filter(numero="FV-CROSS-002").exists())

    # ── commit_batch (LOOP 7) ──────────────────────────────────────────

    def test_commit_creates_factura_pendiente_sin_xml_ni_items(self):
        content = _csv_bytes(
            [
                [
                    "FE",
                    "FV-COMMIT-001",
                    "15/01/2026",
                    "901123299",
                    "SINTEL",
                    "900298074",
                    "CLIENTE SAS",
                    "1.500.000,00",
                    "Aceptado",
                    "",
                ]
            ]
        )
        batch, _ = FacturaImportBusinessService.preview_batch(
            filename="x.csv", content=content, max_rows=1000
        )
        FacturaImportBusinessService.validate_batch(batch)
        FacturaImportBusinessService.commit_batch(batch)

        factura = Factura.objects.get(numero="FV-COMMIT-001")
        self.assertEqual(factura.source_system, Factura.SourceSystem.DIAN_LISTADO)
        self.assertEqual(factura.origen, Factura.Origen.EXTERNO)
        self.assertEqual(factura.naturaleza, Factura.Naturaleza.VENTA)
        self.assertEqual(factura.total, 1500000)
        # Nunca se escribe el listado como si fuera el XML UBL (Secc. 0.2 del plan).
        self.assertFalse(factura.anexos.ubl_xml)
        # Nunca se fabrican lineas de factura inexistentes.
        self.assertEqual(factura.items.count(), 0)

        batch.refresh_from_db()
        self.assertEqual(batch.status, FacturaImportBatch.Status.COMPLETED)
        self.assertEqual(batch.rows_created, 1)

        row = FacturaImportRow.objects.get(batch=batch)
        self.assertEqual(row.status, FacturaImportRow.Status.CREATED)
        self.assertEqual(row.matched_factura_id, factura.id)

    def test_commit_fails_row_when_empresa_nit_does_not_match(self):
        """Fila claramente ajena a este tenant: guardar_desde_dto() la rechaza, no debe tumbar el batch."""
        content = _csv_bytes(
            [
                [
                    "FE",
                    "FV-AJENO-001",
                    "15/01/2026",
                    "111111111",
                    "OTRA EMPRESA",
                    "222222222",
                    "OTRO CLIENTE",
                    "100000",
                    "Aceptado",
                    "",
                ]
            ]
        )
        batch, _ = FacturaImportBusinessService.preview_batch(
            filename="x.csv", content=content, max_rows=1000
        )
        FacturaImportBusinessService.validate_batch(batch)
        FacturaImportBusinessService.commit_batch(batch)

        self.assertFalse(Factura.objects.filter(numero="FV-AJENO-001").exists())
        row = FacturaImportRow.objects.get(batch=batch)
        self.assertEqual(row.status, FacturaImportRow.Status.FAILED)
        self.assertEqual(row.error_code, "empresa_nit_mismatch")

        batch.refresh_from_db()
        self.assertEqual(batch.status, FacturaImportBatch.Status.PARTIAL)

    def test_commit_requires_ready_status(self):
        content = _csv_bytes(
            [
                [
                    "FE",
                    "FV-X",
                    "15/01/2026",
                    "901123299",
                    "SINTEL",
                    "900298074",
                    "CLIENTE",
                    "100000",
                    "",
                    "",
                ]
            ]
        )
        batch, _ = FacturaImportBusinessService.preview_batch(
            filename="x.csv", content=content, max_rows=1000
        )
        # Todavia en PREVIEW, no se valido -- commit debe rechazar.
        with self.assertRaises(FacturaImportError):
            FacturaImportBusinessService.commit_batch(batch)
