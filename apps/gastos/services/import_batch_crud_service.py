"""
GastoImportCRUDService -- persistencia pura de GastoImportBatch/Row.

Mismo mirror que `apps/empleados/services/import_batch_crud_service.py`.
"""

from __future__ import annotations

from typing import Any

from django.db import IntegrityError, transaction

from apps.gastos.models import GastoImportBatch, GastoImportRow


class GastoImportCRUDService:
    @staticmethod
    @transaction.atomic
    def crear_o_recuperar_batch(
        *,
        filename: str,
        format: str,
        sha256: str,
        created_by=None,
        metadata: dict | None = None,
    ) -> tuple[GastoImportBatch, bool]:
        try:
            with transaction.atomic():
                batch = GastoImportBatch.objects.create(
                    filename=filename,
                    format=format,
                    sha256=sha256,
                    created_by=created_by,
                    metadata=metadata or {},
                )
            return batch, True
        except IntegrityError:
            batch = GastoImportBatch.objects.get(sha256=sha256)
            return batch, False

    @staticmethod
    def bulk_crear_rows(batch: GastoImportBatch, rows: list[dict[str, Any]]) -> int:
        objs = [
            GastoImportRow(
                batch=batch,
                row_number=r["row_number"],
                raw_data=r["raw_data"],
                normalized_data=r.get("normalized_data") or {},
            )
            for r in rows
        ]
        created = GastoImportRow.objects.bulk_create(objs, batch_size=500)
        return len(created)

    @staticmethod
    def actualizar_batch(batch: GastoImportBatch, **fields) -> GastoImportBatch:
        for key, value in fields.items():
            setattr(batch, key, value)
        batch.save(update_fields=list(fields.keys()))
        return batch

    @staticmethod
    def actualizar_row(row: GastoImportRow, **fields) -> GastoImportRow:
        for key, value in fields.items():
            setattr(row, key, value)
        row.save(update_fields=list(fields.keys()))
        return row
