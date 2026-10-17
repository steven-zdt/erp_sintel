"""
ProveedorImportSelectors -- consultas optimizadas para
ProveedorImportBatch/ProveedorImportRow. Mismo mirror que
`apps/empleados/services/import_batch_selectors.py`.
"""

from __future__ import annotations

from apps.proveedores.models import ProveedorImportBatch, ProveedorImportRow

BATCH_FIELDS = (
    "id",
    "uuid",
    "filename",
    "format",
    "sha256",
    "status",
    "rows_total",
    "rows_valid",
    "rows_invalid",
    "rows_created",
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
    "matched_proveedor_id",
    "error_code",
    "error_message",
    "created_at",
    "batch_id",
)


class ProveedorImportSelectors:
    @staticmethod
    def qs_batches():
        return ProveedorImportBatch.objects.only(*BATCH_FIELDS).order_by("-created_at")

    @staticmethod
    def get_batch(batch_uuid: str) -> ProveedorImportBatch | None:
        return ProveedorImportBatch.objects.filter(uuid=batch_uuid).only(*BATCH_FIELDS).first()

    @staticmethod
    def qs_rows(batch_uuid: str, status: str | None = None):
        qs = (
            ProveedorImportRow.objects.filter(batch__uuid=batch_uuid)
            .only(*ROW_FIELDS)
            .order_by("row_number")
        )
        if status:
            qs = qs.filter(status=status)
        return qs
