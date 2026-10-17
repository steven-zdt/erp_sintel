"""
ProveedorImportCRUDService -- persistencia pura de ProveedorImportBatch/Row.

Mismo mirror que `apps/empleados/services/import_batch_crud_service.py`.
"""

from __future__ import annotations

from typing import Any

from django.db import IntegrityError, transaction

from apps.proveedores.models import ProveedorImportBatch, ProveedorImportRow


class ProveedorImportCRUDService:
    @staticmethod
    @transaction.atomic
    def crear_o_recuperar_batch(
        *,
        filename: str,
        format: str,
        sha256: str,
        created_by=None,
        metadata: dict | None = None,
    ) -> tuple[ProveedorImportBatch, bool]:
        try:
            with transaction.atomic():
                batch = ProveedorImportBatch.objects.create(
                    filename=filename,
                    format=format,
                    sha256=sha256,
                    created_by=created_by,
                    metadata=metadata or {},
                )
            return batch, True
        except IntegrityError:
            batch = ProveedorImportBatch.objects.get(sha256=sha256)
            return batch, False

    @staticmethod
    def bulk_crear_rows(batch: ProveedorImportBatch, rows: list[dict[str, Any]]) -> int:
        objs = [
            ProveedorImportRow(
                batch=batch,
                row_number=r["row_number"],
                raw_data=r["raw_data"],
                normalized_data=r.get("normalized_data") or {},
            )
            for r in rows
        ]
        created = ProveedorImportRow.objects.bulk_create(objs, batch_size=500)
        return len(created)

    @staticmethod
    def actualizar_batch(batch: ProveedorImportBatch, **fields) -> ProveedorImportBatch:
        for key, value in fields.items():
            setattr(batch, key, value)
        batch.save(update_fields=list(fields.keys()))
        return batch

    @staticmethod
    def actualizar_row(row: ProveedorImportRow, **fields) -> ProveedorImportRow:
        for key, value in fields.items():
            setattr(row, key, value)
        row.save(update_fields=list(fields.keys()))
        return row
