"""
FacturaImportSelectors — Consultas optimizadas (Zero Waste) para
FacturaImportBatch/FacturaImportRow.
"""

from __future__ import annotations

from apps.facturas.models import FacturaImportBatch, FacturaImportRow

BATCH_FIELDS = (
    "id",
    "uuid",
    "filename",
    "format",
    "sha256",
    "source",
    "status",
    "rows_total",
    "rows_valid",
    "rows_invalid",
    "rows_created",
    "rows_matched",
    "rows_duplicate",
    "created_at",
    "finished_at",
    "metadata",
)

ROW_FIELDS = (
    "id",
    "uuid",
    "row_number",
    "raw_data",
    "normalized_data",
    "status",
    "match_type",
    "matched_factura_id",
    "error_code",
    "error_message",
    "created_at",
    "batch_id",
)


class FacturaImportSelectors:
    @staticmethod
    def qs_batches():
        return (
            FacturaImportBatch.objects.all()
            .only(*BATCH_FIELDS)
            .order_by("-created_at")
        )

    @staticmethod
    def get_batch(batch_uuid: str) -> FacturaImportBatch | None:
        return (
            FacturaImportBatch.objects.filter(uuid=batch_uuid)
            .only(*BATCH_FIELDS)
            .first()
        )

    @staticmethod
    def qs_rows(batch_uuid: str, status: str | None = None):
        qs = (
            FacturaImportRow.objects.filter(batch__uuid=batch_uuid)
            .only(*ROW_FIELDS)
            .order_by("row_number")
        )
        if status:
            qs = qs.filter(status=status)
        return qs

    @staticmethod
    def find_duplicate_row_in_other_batches(
        exclude_batch_id: int, cufe: str | None, numero: str | None
    ) -> FacturaImportRow | None:
        """
        LOOP 8 (nivel fila): busca si esta identidad documental ya aparecio
        en OTRO batch de la misma empresa (cross-batch dedup) -- usa CUFE
        cuando existe, sino numero (fallback, ver LOOP 8).
        """
        if cufe:
            match = (
                FacturaImportRow.objects.filter(
                    normalized_data__cufe=cufe
                )
                .exclude(batch_id=exclude_batch_id)
                .only(*ROW_FIELDS)
                .first()
            )
            if match:
                return match
        if numero:
            return (
                FacturaImportRow.objects.filter(
                    normalized_data__document_number=numero
                )
                .exclude(batch_id=exclude_batch_id)
                .only(*ROW_FIELDS)
                .first()
            )
        return None
