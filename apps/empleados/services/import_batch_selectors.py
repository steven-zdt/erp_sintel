"""
EmpleadoImportSelectors -- consultas optimizadas (Zero Waste) para
EmpleadoImportBatch/EmpleadoImportRow. Mismo mirror que
`apps/facturas/services/import_batch_selectors.py`, simplificado
(aqui no hay deteccion cross-batch por CUFE -- el duplicado real se valida
contra `Empleado` directamente, ver `import_batch_business_service.py`).
"""

from __future__ import annotations

from apps.empleados.models import EmpleadoImportBatch, EmpleadoImportRow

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
    "matched_empleado_id",
    "error_code",
    "error_message",
    "created_at",
    "batch_id",
)


class EmpleadoImportSelectors:
    @staticmethod
    def qs_batches():
        return (
            EmpleadoImportBatch.objects.all()
            .only(*BATCH_FIELDS)
            .order_by("-created_at")
        )

    @staticmethod
    def get_batch(batch_uuid: str) -> EmpleadoImportBatch | None:
        return (
            EmpleadoImportBatch.objects.filter(uuid=batch_uuid)
            .only(*BATCH_FIELDS)
            .first()
        )

    @staticmethod
    def qs_rows(batch_uuid: str, status: str | None = None):
        qs = (
            EmpleadoImportRow.objects.filter(batch__uuid=batch_uuid)
            .only(*ROW_FIELDS)
            .order_by("row_number")
        )
        if status:
            qs = qs.filter(status=status)
        return qs
