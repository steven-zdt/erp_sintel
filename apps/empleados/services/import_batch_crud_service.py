"""
EmpleadoImportCRUDService -- persistencia pura de EmpleadoImportBatch/Row.

Responsabilidad unica: escritura en DB (sin reglas de negocio, sin
validacion, sin llamadas a EmpleadoBusinessService). Mismo patron de capas
que el resto de `empleados` (crud_service -> solo DB, business_service ->
reglas + orquestacion) -- mismo mirror que
`apps/facturas/services/import_batch_crud_service.py`.
"""

from __future__ import annotations

from typing import Any

from django.db import IntegrityError, transaction

from apps.empleados.models import EmpleadoImportBatch, EmpleadoImportRow


class EmpleadoImportCRUDService:
    @staticmethod
    @transaction.atomic
    def crear_o_recuperar_batch(
        *,
        filename: str,
        format: str,
        sha256: str,
        created_by=None,
        metadata: dict | None = None,
    ) -> tuple[EmpleadoImportBatch, bool]:
        """
        Crea un EmpleadoImportBatch nuevo, o recupera el existente si ya
        hay uno con el mismo (sha256) -- dos cargas del mismo
        archivo (concurrentes o no) colapsan en 1 solo expediente via la
        UniqueConstraint del modelo, nunca via un SELECT previo (que no
        protege contra la carrera).

        Returns:
            (batch, created) -- created=False si se recupero uno existente.
        """
        try:
            with transaction.atomic():
                batch = EmpleadoImportBatch.objects.create(
                    filename=filename,
                    format=format,
                    sha256=sha256,
                    created_by=created_by,
                    metadata=metadata or {},
                )
            return batch, True
        except IntegrityError:
            batch = EmpleadoImportBatch.objects.get(sha256=sha256)
            return batch, False

    @staticmethod
    def bulk_crear_rows(batch: EmpleadoImportBatch, rows: list[dict[str, Any]]) -> int:
        """
        Inserta EmpleadoImportRow en bloque. `rows` es una lista de dicts
        con claves: row_number, raw_data, normalized_data.
        """
        objs = [
            EmpleadoImportRow(
                batch=batch,
                row_number=r["row_number"],
                raw_data=r["raw_data"],
                normalized_data=r.get("normalized_data") or {},
            )
            for r in rows
        ]
        created = EmpleadoImportRow.objects.bulk_create(objs, batch_size=500)
        return len(created)

    @staticmethod
    def actualizar_batch(batch: EmpleadoImportBatch, **fields) -> EmpleadoImportBatch:
        for key, value in fields.items():
            setattr(batch, key, value)
        batch.save(update_fields=list(fields.keys()))
        return batch

    @staticmethod
    def actualizar_row(row: EmpleadoImportRow, **fields) -> EmpleadoImportRow:
        for key, value in fields.items():
            setattr(row, key, value)
        row.save(update_fields=list(fields.keys()))
        return row
