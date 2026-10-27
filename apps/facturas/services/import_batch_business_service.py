"""
FacturaImportBusinessService — orquestacion de la importacion de listados
DIAN (PLAN_FACTURAS_IMPORTACION_LISTADOS_DIAN_CSV_XLS_XLSX_LOOP.md, LOOPs 6-8).

Flujo (ver LOOP 0 del plan):
    CSV/XLS/XLSX DIAN
        -> parse_invoice_list() (LOOP 3, modulo aparte)
        -> preview_batch()   crea el batch + filas en PREVIEW, NINGUNA Factura
        -> validate_batch()  matching (LOOP 6) + deteccion de duplicados (LOOP 8)
        -> commit_batch()    solo aqui se puede crear una Factura "pendiente
                              de completar" -- unicamente para filas
                              NEW_PENDING_DOCUMENT con evidencia suficiente,
                              via FacturaBusinessService.guardar_desde_dto()
                              (SSoT real de creacion, LOOP 7 -- nunca se
                              duplica esa logica aqui).

No crea NUNCA: lineas de factura, impuestos detallados, CUFE "validado",
ni escribe el listado en FacturaAnexos.ubl_xml (Secc. 0.2 del plan).
"""

from __future__ import annotations

import logging
from typing import Any

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.empresa.models import Empresa
from apps.facturas.models import Factura, FacturaImportBatch, FacturaImportRow, NotaCredito
from apps.facturas.services.business_service import FacturaBusinessService, same_nit
from apps.facturas.services.import_batch_crud_service import FacturaImportCRUDService
from apps.facturas.services.import_batch_selectors import FacturaImportSelectors

logger = logging.getLogger("facturas.import_batch")

# LOOP 9: por encima de este numero de filas, validate/commit se deben
# delegar a Celery (ver api/mixins/factura_import_list_mixin.py) en vez de
# bloquear la request. Es solo el UMBRAL; el enqueue vive en el mixin/tasks,
# no aqui -- estas funciones son agnosticas de sync/async (las llama
# directamente el endpoint sincronico O la tarea Celery, mismo codigo).
ASYNC_ROW_THRESHOLD = 500

# Filas requeridas para poder crear una Factura "pendiente" (LOOP 7):
# numero + ambos NIT, igual que el minimo que exige guardar_desde_dto().
_MIN_FIELDS_FOR_NEW_DOCUMENT = ("document_number", "emitter_nit", "receiver_nit")


class FacturaImportError(Exception):
    """Error de orquestacion de la importacion (estado invalido, batch no encontrado, etc.)."""


def _row_identity_key(normalized: dict[str, Any]) -> str | None:
    """Clave de identidad documental para deduplicar (LOOP 8): CUFE si existe, sino numero."""
    return normalized.get("cufe") or normalized.get("document_number") or None


def _map_estado(status_text: str | None) -> str:
    """
    Traduce el 'status' textual del listado DIAN a Factura.Estado --
    conservador: solo reconoce rechazo/anulacion explicitos, todo lo demas
    (incluido vacio) cae en ACEPTADA, mismo criterio que ya usa
    guardar_desde_dto() para CUALQUIER importacion externa (XML incluido) --
    no es una garantia nueva introducida por el listado, ya es el default
    existente para Origen.EXTERNO.
    """
    text = (status_text or "").strip().lower()
    if "rechaz" in text:
        return Factura.Estado.RECHAZADA
    if "anula" in text:
        return Factura.Estado.ANULADA
    return Factura.Estado.ACEPTADA


class FacturaImportBusinessService:
    # ── LOOP 2-5: preview (parsear + stage, SIN persistir Factura) ────────

    @staticmethod
    def preview_batch(
        *,
        filename: str,
        content: bytes,
        created_by=None,
        sheet_name: str | int | None = None,
        mapping: dict[str, str] | None = None,
        max_rows: int,
    ) -> tuple[FacturaImportBatch, bool]:
        """
        Parsea el archivo y crea (o recupera, LOOP 8) el FacturaImportBatch
        + sus FacturaImportRow en estado PENDING. No crea ninguna Factura.

        Returns:
            (batch, was_reused) -- was_reused=True si ya existia un batch
            con el mismo (sha256) y se devolvio ese en su lugar
            SIN volver a parsear ni duplicar filas.
        """
        import hashlib

        from services.document_parser.facturas.list_parser import parse_invoice_list

        sha256_hash = hashlib.sha256(content).hexdigest()

        batch, created = FacturaImportCRUDService.crear_o_recuperar_batch(
            filename=filename[:255] if filename else "listado",
            format="",  # se completa abajo tras detectar formato real
            sha256=sha256_hash,
            created_by=created_by,
        )

        if not created:
            logger.info(
                "import_batch_preview_reused",
                extra={"batch_uuid": str(batch.uuid)},
            )
            return batch, True

        try:
            parsed = parse_invoice_list(
                content=content,
                filename=filename,
                sheet_name=sheet_name,
                mapping=mapping,
                max_rows=max_rows,
            )
        except Exception as exc:
            FacturaImportCRUDService.actualizar_batch(
                batch,
                status=FacturaImportBatch.Status.FAILED,
                finished_at=timezone.now(),
                metadata={**batch.metadata, "error": str(exc)},
            )
            logger.warning(
                "import_batch_preview_parse_failed",
                extra={"batch_uuid": str(batch.uuid), "error": str(exc)[:300]},
            )
            raise

        titular = parsed.get("titular_nit")
        if titular:
            empresa = Empresa.get_solo()
            if empresa is None or not same_nit(titular, empresa.nit):
                FacturaImportCRUDService.actualizar_batch(
                    batch,
                    status=FacturaImportBatch.Status.FAILED,
                    finished_at=timezone.now(),
                    metadata={**batch.metadata, "error": "reporte_de_otro_nit"},
                )
                raise FacturaImportError(
                    f"El reporte es del NIT {titular} y la empresa configurada es el NIT "
                    f"{empresa.nit if empresa else '(sin configurar)'}: no se importa."
                )

        from services.document_parser.facturas.dian_list_contract import (
            serialize_row_for_storage,
        )

        rows_payload = [
            {
                "row_number": row["source_row_number"],
                "raw_data": serialize_row_for_storage(raw_row),
                "normalized_data": serialize_row_for_storage(row),
            }
            for row, raw_row in zip(parsed["rows"], parsed["rows_raw"], strict=True)
        ]
        FacturaImportCRUDService.bulk_crear_rows(batch, rows_payload)

        # LOOP 13: resumen para la UI (rango de fechas + NIT emisor/receptor
        # detectados) -- solo lectura de lo que el listado realmente trae,
        # no se infiere ni valida nada nuevo aqui.
        issue_dates = [r.get("issue_date") for r in parsed["rows"] if r.get("issue_date")]
        date_range = {
            "min": min(issue_dates).isoformat() if issue_dates else None,
            "max": max(issue_dates).isoformat() if issue_dates else None,
        }
        emitter_nits = sorted({r["emitter_nit"] for r in parsed["rows"] if r.get("emitter_nit")})
        receiver_nits = sorted({r["receiver_nit"] for r in parsed["rows"] if r.get("receiver_nit")})

        FacturaImportCRUDService.actualizar_batch(
            batch,
            format=parsed["format"],
            rows_total=parsed["row_count"],
            metadata={
                **batch.metadata,
                "mapping": parsed["mapping"],
                "columns": parsed["columns"],
                "sheet": parsed.get("sheet"),
                "warnings": parsed["warnings"],
                "preambulo": parsed.get("preambulo") or {},
                "date_range": date_range,
                "emitter_nits": emitter_nits[:10],
                "receiver_nits": receiver_nits[:10],
            },
        )

        logger.info(
            "import_batch_preview_ok",
            extra={
                "batch_uuid": str(batch.uuid),
                "format": parsed["format"],
                "row_count": parsed["row_count"],
            },
        )
        return batch, False

    # ── LOOP 6+8: validate (matching + duplicados, SIN persistir Factura) ──

    @staticmethod
    def match_row(normalized: dict[str, Any]) -> tuple[str, Any | None]:
        """
        Determina el tipo de coincidencia de una fila contra Facturas/Notas
        de Credito existentes (LOOP 6, orden de prioridad):
            1. CUFE exacto
            2. CUDE exacto (NC/ND)
            3. numero (unique) + NIT emisor o receptor confirma
            4. numero coincide pero ningun NIT confirma -> revision manual
            5. sin coincidencia: NEW_PENDING_DOCUMENT si hay evidencia
               minima, sino INVALID_ROW.

        Returns:
            (match_type, factura_o_None)
        """
        cufe = normalized.get("cufe")
        cude = normalized.get("cude")
        numero = normalized.get("document_number")
        emitter_nit = normalized.get("emitter_nit")
        receiver_nit = normalized.get("receiver_nit")

        if cufe:
            factura = (
                Factura.objects.filter(cufe=cufe)
                .only("id", "uuid", "numero", "cufe", "emisor_nit", "receptor_nit")
                .first()
            )
            if factura:
                return FacturaImportRow.Status.MATCH_EXACT, factura

        if cude:
            nota = (
                NotaCredito.objects.filter(cude=cude)
                .select_related("factura")
                .only("id", "cude", "factura__id", "factura__uuid", "factura__numero")
                .first()
            )
            if nota and nota.factura:
                return FacturaImportRow.Status.MATCH_EXACT, nota.factura

        if numero:
            factura = (
                Factura.objects.filter(numero=numero)
                .only("id", "uuid", "numero", "cufe", "emisor_nit", "receptor_nit")
                .first()
            )
            if factura:
                confirmed = (emitter_nit and same_nit(emitter_nit, factura.emisor_nit)) or (
                    receiver_nit and same_nit(receiver_nit, factura.receptor_nit)
                )
                if confirmed:
                    return FacturaImportRow.Status.MATCH_PROBABLE, factura
                return FacturaImportRow.Status.REQUIRES_REVIEW, factura

        has_min_evidence = all(normalized.get(f) for f in _MIN_FIELDS_FOR_NEW_DOCUMENT)
        if has_min_evidence:
            return FacturaImportRow.Status.NEW_PENDING_DOCUMENT, None

        if numero or cufe:
            # Hay algo de identidad pero falta NIT emisor/receptor -- no es
            # seguro crear un documento fiscal con eso, pero tampoco es
            # basura: se deja para revision manual en vez de descartarla.
            return FacturaImportRow.Status.REQUIRES_REVIEW, None

        return FacturaImportRow.Status.INVALID, None

    @staticmethod
    def validate_batch(batch: FacturaImportBatch) -> FacturaImportBatch:
        """
        Ejecuta matching + deteccion de duplicados sobre TODAS las filas
        PENDING del batch. No crea ninguna Factura (LOOP 6/8 son solo
        clasificacion); eso ocurre unicamente en commit_batch().
        """
        if batch.status not in (
            FacturaImportBatch.Status.PREVIEW,
            FacturaImportBatch.Status.VALIDATING,
        ):
            raise FacturaImportError(
                f"El batch esta en estado '{batch.status}', no se puede validar de nuevo."
            )

        FacturaImportCRUDService.actualizar_batch(
            batch, status=FacturaImportBatch.Status.VALIDATING
        )

        seen_in_batch: set[str] = set()
        rows_valid = rows_invalid = rows_matched = rows_duplicate = 0

        rows = FacturaImportRow.objects.filter(batch=batch).order_by("row_number")
        for row in rows.iterator():
            normalized = row.normalized_data or {}
            identity = _row_identity_key(normalized)

            is_duplicate = False
            if identity:
                if identity in seen_in_batch:
                    is_duplicate = True
                else:
                    seen_in_batch.add(identity)
                    cross_batch = FacturaImportSelectors.find_duplicate_row_in_other_batches(
                        batch.id,
                        cufe=normalized.get("cufe"),
                        numero=normalized.get("document_number"),
                    )
                    if cross_batch and cross_batch.status in (
                        FacturaImportRow.Status.CREATED,
                        FacturaImportRow.Status.MATCH_EXACT,
                        FacturaImportRow.Status.MATCH_PROBABLE,
                    ):
                        is_duplicate = True

            if is_duplicate:
                FacturaImportCRUDService.actualizar_row(
                    row, status=FacturaImportRow.Status.DUPLICATE_ROW, match_type="DUPLICATE_ROW"
                )
                rows_duplicate += 1
                rows_valid += 1  # una fila duplicada es "valida" (se reconocio), solo no se crea de nuevo
                continue

            match_type, factura = FacturaImportBusinessService.match_row(normalized)
            FacturaImportCRUDService.actualizar_row(
                row,
                status=match_type,
                match_type=match_type,
                matched_factura=factura,
            )

            if match_type == FacturaImportRow.Status.INVALID:
                rows_invalid += 1
            else:
                rows_valid += 1
                if match_type in (
                    FacturaImportRow.Status.MATCH_EXACT,
                    FacturaImportRow.Status.MATCH_PROBABLE,
                ):
                    rows_matched += 1

        FacturaImportCRUDService.actualizar_batch(
            batch,
            status=FacturaImportBatch.Status.READY,
            rows_valid=rows_valid,
            rows_invalid=rows_invalid,
            rows_matched=rows_matched,
            rows_duplicate=rows_duplicate,
        )
        logger.info(
            "import_batch_validated",
            extra={
                "batch_uuid": str(batch.uuid),
                "rows_valid": rows_valid,
                "rows_invalid": rows_invalid,
                "rows_matched": rows_matched,
                "rows_duplicate": rows_duplicate,
            },
        )
        return batch

    # ── LOOP 7: commit (unico punto donde se puede crear una Factura) ──────

    @staticmethod
    def _build_minimal_dto(normalized: dict[str, Any]) -> dict[str, Any]:
        """
        DTO MINIMO desde una fila de listado -- solo los campos que el
        listado realmente trae (Secc. 0.2 del plan: nunca inventar lineas,
        impuestos ni CUFE "validado"). guardar_desde_dto() nunca crea
        ItemFactura desde este DTO (no hay clave 'items'), asi que no hay
        riesgo de fabricar lineas inexistentes.
        """
        # issue_date ya viene como string ISO ("YYYY-MM-DD") -- se guardo
        # json-safe en preview_batch() (serialize_row_for_storage()), no es
        # un objeto date en memoria a esta altura. Se le agrega hora+tz
        # Colombia (mismo patron que excel_parser.py::_normalize_fecha())
        # para que parse_datetime() en guardar_desde_dto() devuelva un
        # datetime aware -- sin esto quedaba naive (RuntimeWarning real,
        # verificado con pytest) porque "YYYY-MM-DD" a secas si lo parsea
        # Django pero sin tzinfo.
        issue_date = normalized.get("issue_date")
        fecha_emision = f"{issue_date}T00:00:00-05:00" if issue_date else None
        return {
            "document_type": "invoice.list.dian",
            "type": "invoice",
            "numero": normalized.get("document_number"),
            "prefijo": normalized.get("prefix") or "",
            "identificadores": {"cufe": normalized.get("cufe") or ""},
            "cufe": normalized.get("cufe") or "",
            "fecha_emision": fecha_emision,
            "estado": _map_estado(normalized.get("status")),
            "emisor": {
                "nit": normalized.get("emitter_nit") or "",
                "razon_social": normalized.get("emitter_name") or "",
            },
            "receptor": {
                "nit": normalized.get("receiver_nit") or "",
                "razon_social": normalized.get("receiver_name") or "",
            },
            "totales": {
                "total": str(normalized["total"]) if normalized.get("total") is not None else "0",
            },
            "source_system": Factura.SourceSystem.DIAN_LISTADO,
        }

    @staticmethod
    def _commit_row(row: FacturaImportRow) -> None:
        """Procesa UNA fila NEW_PENDING_DOCUMENT -- crea la Factura o marca FAILED."""
        dto = FacturaImportBusinessService._build_minimal_dto(row.normalized_data or {})
        try:
            with transaction.atomic():
                result, code = FacturaBusinessService.guardar_desde_dto(
                    dto
                )
        except IntegrityError as exc:
            FacturaImportCRUDService.actualizar_row(
                row,
                status=FacturaImportRow.Status.FAILED,
                error_code="integrity_error",
                error_message=str(exc)[:500],
            )
            return
        except DjangoValidationError as exc:
            # guardar_desde_dto() la lanza (no la retorna) cuando el NIT de
            # la empresa activa no coincide ni con emisor ni con receptor --
            # fila genuinamente ajena a esta empresa, no un bug.
            mensaje = "; ".join(exc.messages) if hasattr(exc, "messages") else str(exc)
            FacturaImportCRUDService.actualizar_row(
                row,
                status=FacturaImportRow.Status.FAILED,
                error_code="empresa_nit_mismatch",
                error_message=mensaje[:500],
            )
            return
        except Exception as exc:  # noqa: BLE001 -- aislar errores por fila, no tumbar el batch
            logger.exception(
                "import_batch_commit_row_error", extra={"row_uuid": str(row.uuid)}
            )
            FacturaImportCRUDService.actualizar_row(
                row,
                status=FacturaImportRow.Status.FAILED,
                error_code="unexpected_error",
                error_message=str(exc)[:500],
            )
            return

        if code >= 400:
            FacturaImportCRUDService.actualizar_row(
                row,
                status=FacturaImportRow.Status.FAILED,
                error_code=result.get("error", "commit_error"),
                error_message=str(result.get("message", ""))[:500],
            )
            return

        factura = Factura.objects.filter(id=result.get("id")).only("id").first()
        if result.get("created", code == 201):
            FacturaImportCRUDService.actualizar_row(
                row,
                status=FacturaImportRow.Status.CREATED,
                match_type=FacturaImportRow.Status.CREATED,
                matched_factura=factura,
            )
        else:
            # guardar_desde_dto() detecto por su cuenta que ya existia
            # (carrera con otro import/upload) -- se trata como match, no
            # como creacion nueva.
            FacturaImportCRUDService.actualizar_row(
                row,
                status=FacturaImportRow.Status.MATCH_EXACT,
                match_type=FacturaImportRow.Status.MATCH_EXACT,
                matched_factura=factura,
            )

    @staticmethod
    def commit_batch(batch: FacturaImportBatch) -> FacturaImportBatch:
        """
        Ejecuta la persistencia real: SOLO las filas NEW_PENDING_DOCUMENT
        generan una Factura nueva (via guardar_desde_dto(), LOOP 7). Las
        filas MATCH_*/DUPLICATE_ROW/INVALID/REQUIRES_REVIEW no se tocan aqui
        -- ya quedaron clasificadas en validate_batch().
        """
        if batch.status != FacturaImportBatch.Status.READY:
            raise FacturaImportError(
                f"El batch esta en estado '{batch.status}', debe estar READY para importar."
            )

        FacturaImportCRUDService.actualizar_batch(
            batch, status=FacturaImportBatch.Status.PROCESSING
        )

        pending_rows = FacturaImportRow.objects.filter(
            batch=batch, status=FacturaImportRow.Status.NEW_PENDING_DOCUMENT
        ).order_by("row_number")

        rows_created = 0
        rows_matched_during_commit = 0
        rows_failed = 0
        for row in pending_rows.iterator():
            before_status = row.status
            FacturaImportBusinessService._commit_row(row)
            row.refresh_from_db(fields=["status"])
            if row.status == FacturaImportRow.Status.CREATED:
                rows_created += 1
            elif row.status == FacturaImportRow.Status.MATCH_EXACT and before_status != row.status:
                rows_matched_during_commit += 1
            elif row.status == FacturaImportRow.Status.FAILED:
                rows_failed += 1

        final_status = (
            FacturaImportBatch.Status.PARTIAL if rows_failed else FacturaImportBatch.Status.COMPLETED
        )
        FacturaImportCRUDService.actualizar_batch(
            batch,
            status=final_status,
            rows_created=batch.rows_created + rows_created,
            rows_matched=batch.rows_matched + rows_matched_during_commit,
            finished_at=timezone.now(),
        )
        logger.info(
            "import_batch_committed",
            extra={
                "batch_uuid": str(batch.uuid),
                "status": final_status,
                "rows_created": rows_created,
                "rows_failed": rows_failed,
            },
        )
        return batch
