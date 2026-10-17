"""
FacturaImportCRUDService — persistencia pura de FacturaImportBatch/Row.

Responsabilidad única: escritura en DB (sin reglas de negocio, sin
matching, sin llamadas a FacturaBusinessService). Sigue el mismo patron de
capas que el resto de `facturas` (crud_service -> solo DB,
business_service -> reglas + orquestacion).
"""

from __future__ import annotations

from typing import Any

from django.db import IntegrityError, transaction

from apps.facturas.models import FacturaImportBatch, FacturaImportRow


class FacturaImportCRUDService:
    @staticmethod
    @transaction.atomic
    def crear_o_recuperar_batch(
        *,
        filename: str,
        format: str,
        sha256: str,
        created_by=None,
        metadata: dict | None = None,
    ) -> tuple[FacturaImportBatch, bool]:
        """
        Crea un FacturaImportBatch nuevo, o recupera el existente si ya
        existe uno con el mismo (sha256) -- LOOP 8: dos cargas del
        mismo archivo (concurrentes o no) colapsan en 1 solo expediente via
        la UniqueConstraint del modelo, nunca via un SELECT previo (que no
        protege contra la carrera).

        Returns:
            (batch, created) -- created=False si se recupero uno existente.
        """
        try:
            with transaction.atomic():
                batch = FacturaImportBatch.objects.create(
                    filename=filename,
                    format=format,
                    sha256=sha256,
                    created_by=created_by,
                    metadata=metadata or {},
                )
            return batch, True
        except IntegrityError:
            batch = FacturaImportBatch.objects.get(sha256=sha256)
            return batch, False

    @staticmethod
    def bulk_crear_rows(batch: FacturaImportBatch, rows: list[dict[str, Any]]) -> int:
        """
        Inserta FacturaImportRow en bloque. `rows` es una lista de dicts con
        claves: row_number, raw_data, normalized_data.
        """
        objs = [
            FacturaImportRow(
                batch=batch,
                row_number=r["row_number"],
                raw_data=r["raw_data"],
                normalized_data=r.get("normalized_data") or {},
            )
            for r in rows
        ]
        created = FacturaImportRow.objects.bulk_create(objs, batch_size=500)
        return len(created)

    @staticmethod
    def actualizar_batch(batch: FacturaImportBatch, **fields) -> FacturaImportBatch:
        for key, value in fields.items():
            setattr(batch, key, value)
        batch.save(update_fields=list(fields.keys()))
        return batch

    @staticmethod
    def actualizar_row(row: FacturaImportRow, **fields) -> FacturaImportRow:
        for key, value in fields.items():
            setattr(row, key, value)
        row.save(update_fields=list(fields.keys()))
        return row

    @staticmethod
    def eliminar_rows_de_batch(batch: FacturaImportBatch) -> int:
        """Usado cuando se re-parsea un batch en PREVIEW (reemplaza filas viejas)."""
        count, _ = FacturaImportRow.objects.filter(batch=batch).delete()
        return count
