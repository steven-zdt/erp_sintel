"""
GastoImportBusinessService -- orquestacion de la importacion masiva de
gastos (Documentos Soporte) desde Excel/CSV.

PLAN_IMPORTAR_EXPORTAR_GASTOS_EXCEL_CSV_LOOP.md. A diferencia de
Empleados/Proveedores, el commit de cada fila llama
`GastoBusinessService.procesar_gasto()` COMPLETO (no un CRUD de bajo
nivel) -- consecutivo DIAN, calculo de retenciones desde el Proveedor, y
registro Pull Model en Contabilidad son demasiado reales para duplicar o
saltar esa logica aqui.

Flujo: preview_batch() (parsea+stage, PENDING) -> validate_batch()
(resuelve Proveedor por NIT y Resolucion DIAN por numero/vigente, clasifica
VALID/INVALID/DUPLICATE_ROW, nunca crea nada) -> commit_batch() (unico
punto que crea DocumentoSoporte, transaccion POR FILA).
"""

from __future__ import annotations

import hashlib
import logging
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_date

from apps.empresa.models import Sede
from apps.gastos.choices.categoria_contable import CATEGORIA_CONTABLE_CHOICES
from apps.gastos.models import DocumentoSoporte, GastoImportBatch, GastoImportRow, ResolucionDIAN
from apps.gastos.services.business_service import GastoBusinessService
from apps.gastos.services.import_batch_crud_service import GastoImportCRUDService
from apps.gastos.services.import_parser import GastoImportParsingError, parsear_archivo
from apps.proveedores.models import Proveedor

logger = logging.getLogger("gastos.import_batch")

_CATEGORIA_VALIDAS = {c[0] for c in CATEGORIA_CONTABLE_CHOICES}

_REQUIRED_FIELDS = ("proveedor_nit", "fecha", "subtotal")

_ETIQUETA_CAMPO = {
    "proveedor_nit": "Proveedor NIT",
    "fecha": "Fecha",
    "subtotal": "Subtotal",
}

_ETIQUETA_ESTADO_BATCH = {
    "PREVIEW": "previsualizado",
    "VALIDATING": "validando",
    "READY": "listo para importar",
    "PROCESSING": "procesando",
    "COMPLETED": "completado",
    "PARTIAL": "completado con errores",
    "FAILED": "fallido",
    "CANCELED": "cancelado",
}

_FACTURABLE_SI = {"SI", "SÍ", "S", "TRUE", "1", "X"}


def _opciones_legibles(choices) -> str:
    return ", ".join(f"{codigo} ({nombre})" for codigo, nombre in choices)


class GastoImportError(Exception):
    """Error de orquestacion de la importacion (estado invalido, batch no encontrado, etc.)."""


def _parsear_fecha(valor: str) -> date | None:
    valor = (valor or "").strip()
    if not valor:
        return None
    parsed = parse_date(valor)
    if parsed:
        return parsed
    for fmt in ("%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(valor, fmt).date()
        except ValueError:
            continue
    return None


def _resolver_resolucion_vigente() -> tuple[ResolucionDIAN | None, str | None]:
    """Si la fila no especifica Numero Resolucion, usa la unica resolucion
    `vigente=True` -- regla real del propio modelo
    (`models.py`: "Solo una resolucion puede estar vigente")."""
    vigentes = list(ResolucionDIAN.objects.filter(vigente=True).only("id", "numero_resolucion")[:2])
    if not vigentes:
        return (
            None,
            "No hay ninguna Resolución DIAN vigente -- cree una o indique 'Numero Resolucion DIAN' en la fila.",
        )
    if len(vigentes) > 1:
        return (
            None,
            "Hay más de una Resolución DIAN vigente -- indique 'Numero Resolucion DIAN' explícitamente en la fila.",
        )
    return vigentes[0], None


def _validar_fila(raw: dict[str, Any]) -> dict[str, Any]:
    """Valida una fila cruda contra las reglas reales de DocumentoSoporte.
    Retorna status/normalized_data/error_code/error_message. Solo lectura
    (puede consultar Proveedor/ResolucionDIAN/Sede, nunca escribe)."""
    faltantes = [f for f in _REQUIRED_FIELDS if not (raw.get(f) or "").strip()]
    if faltantes:
        etiquetas = [_ETIQUETA_CAMPO.get(f, f) for f in faltantes]
        return {
            "status": GastoImportRow.Status.INVALID,
            "error_code": "campos_faltantes",
            "error_message": f"Faltan datos obligatorios: {', '.join(etiquetas)}.",
            "normalized_data": {},
        }

    nit = raw["proveedor_nit"].strip()
    proveedor = Proveedor.objects.filter(numero_documento=nit).only("id").first()
    if not proveedor:
        return {
            "status": GastoImportRow.Status.INVALID,
            "error_code": "proveedor_invalido",
            "error_message": f"No existe un Proveedor con NIT/documento '{nit}' -- créelo primero, no se autocrea desde este import.",
            "normalized_data": {},
        }

    fecha = _parsear_fecha(raw["fecha"])
    if not fecha:
        return {
            "status": GastoImportRow.Status.INVALID,
            "error_code": "fecha_invalida",
            "error_message": f"La Fecha '{raw['fecha']}' no se pudo interpretar. Use el formato DD/MM/AAAA o AAAA-MM-DD.",
            "normalized_data": {},
        }

    try:
        subtotal = Decimal(raw["subtotal"].strip().replace(",", ""))
        if subtotal <= 0:
            raise InvalidOperation
    except InvalidOperation, ValueError:
        return {
            "status": GastoImportRow.Status.INVALID,
            "error_code": "subtotal_invalido",
            "error_message": f"El Subtotal '{raw['subtotal']}' debe ser un número mayor a 0.",
            "normalized_data": {},
        }

    numero_resolucion = (raw.get("numero_resolucion") or "").strip()
    if numero_resolucion:
        resolucion = (
            ResolucionDIAN.objects.filter(numero_resolucion=numero_resolucion).only("id").first()
        )
        if not resolucion:
            return {
                "status": GastoImportRow.Status.INVALID,
                "error_code": "resolucion_invalida",
                "error_message": f"No existe una Resolución DIAN '{numero_resolucion}'.",
                "normalized_data": {},
            }
    else:
        resolucion, error_resolucion = _resolver_resolucion_vigente()
        if error_resolucion:
            return {
                "status": GastoImportRow.Status.INVALID,
                "error_code": "resolucion_ambigua",
                "error_message": error_resolucion,
                "normalized_data": {},
            }

    categoria_contable = (raw.get("categoria_contable") or "").strip().upper()
    if categoria_contable and categoria_contable not in _CATEGORIA_VALIDAS:
        return {
            "status": GastoImportRow.Status.INVALID,
            "error_code": "categoria_contable_invalida",
            "error_message": f"Categoría Contable '{categoria_contable}' no es válida. Valores aceptados: {_opciones_legibles(CATEGORIA_CONTABLE_CHOICES)}.",
            "normalized_data": {},
        }

    sede_nombre = (raw.get("sede") or "").strip()
    sede = None
    if sede_nombre:
        matches = list(Sede.objects.filter(nombre__iexact=sede_nombre).only("id")[:2])
        if not matches:
            return {
                "status": GastoImportRow.Status.INVALID,
                "error_code": "sede_invalida",
                "error_message": f"Sede: '{sede_nombre}' no existe -- créela primero en Configuración antes de importar.",
                "normalized_data": {},
            }
        if len(matches) > 1:
            return {
                "status": GastoImportRow.Status.INVALID,
                "error_code": "sede_invalida",
                "error_message": f"Sede: '{sede_nombre}' es ambigua -- hay más de una con ese nombre exacto.",
                "normalized_data": {},
            }
        sede = matches[0]

    numero_documento_proveedor = (raw.get("numero_documento_proveedor") or "").strip()

    # Heuristica de duplicado -- gastos no tiene una UniqueConstraint real
    # de negocio (el consecutivo lo asigna el sistema), asi que esto es
    # UX ("ya subio este gasto antes"), no un constraint de DB.
    if numero_documento_proveedor:
        ya_existe = DocumentoSoporte.objects.filter(
            proveedor_id=proveedor.id,
            numero_documento_proveedor=numero_documento_proveedor,
            fecha=fecha,
            anulado=False,
        ).exists()
        if ya_existe:
            return {
                "status": GastoImportRow.Status.DUPLICATE_ROW,
                "error_code": "posible_duplicado",
                "error_message": f"Ya existe un Documento Soporte de este proveedor con el mismo número de documento ('{numero_documento_proveedor}') y fecha -- revise antes de importar de nuevo.",
                "normalized_data": {},
            }

    facturable = raw.get("facturable", "").strip().upper() in _FACTURABLE_SI

    normalized = {
        "proveedor": proveedor.id,
        "resolucion_dian": resolucion.id,
        "fecha": fecha.isoformat(),
        "subtotal": str(subtotal),
        "numero_documento_proveedor": numero_documento_proveedor,
        "categoria_contable": categoria_contable or None,
        "descripcion": (raw.get("descripcion") or "").strip(),
        "facturable": facturable,
    }
    if sede:
        normalized["sede_id"] = sede.id
    return {
        "status": GastoImportRow.Status.VALID,
        "error_code": "",
        "error_message": "",
        "normalized_data": normalized,
    }


class GastoImportBusinessService:
    @staticmethod
    def preview_batch(
        *, filename: str, content: bytes, created_by=None
    ) -> tuple[GastoImportBatch, bool]:
        sha256_hash = hashlib.sha256(content).hexdigest()
        formato = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""

        batch, created = GastoImportCRUDService.crear_o_recuperar_batch(
            filename=filename[:255] if filename else "gastos",
            format=formato,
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
            filas = parsear_archivo(content, filename)
        except GastoImportParsingError as exc:
            GastoImportCRUDService.actualizar_batch(
                batch,
                status=GastoImportBatch.Status.FAILED,
                finished_at=timezone.now(),
                metadata={**batch.metadata, "error": str(exc)},
            )
            logger.warning(
                "import_batch_preview_parse_failed",
                extra={"batch_uuid": str(batch.uuid), "error": str(exc)[:300]},
            )
            raise

        rows_payload = [
            {"row_number": idx + 1, "raw_data": fila, "normalized_data": {}}
            for idx, fila in enumerate(filas)
        ]
        GastoImportCRUDService.bulk_crear_rows(batch, rows_payload)
        GastoImportCRUDService.actualizar_batch(batch, rows_total=len(filas))

        logger.info(
            "import_batch_preview_ok",
            extra={"batch_uuid": str(batch.uuid), "row_count": len(filas)},
        )
        return batch, False

    @staticmethod
    def validate_batch(batch: GastoImportBatch) -> GastoImportBatch:
        if batch.status not in (
            GastoImportBatch.Status.PREVIEW,
            GastoImportBatch.Status.VALIDATING,
        ):
            raise GastoImportError(
                f"Este lote de importación ya está {_ETIQUETA_ESTADO_BATCH.get(batch.status, batch.status)} -- no se puede volver a validar."
            )

        GastoImportCRUDService.actualizar_batch(batch, status=GastoImportBatch.Status.VALIDATING)

        rows_valid = rows_invalid = rows_duplicate = 0
        rows = GastoImportRow.objects.filter(batch=batch).order_by("row_number")
        for row in rows.iterator():
            resultado = _validar_fila(row.raw_data or {})
            GastoImportCRUDService.actualizar_row(
                row,
                status=resultado["status"],
                normalized_data=resultado["normalized_data"],
                error_code=resultado["error_code"],
                error_message=resultado["error_message"],
            )
            if resultado["status"] == GastoImportRow.Status.VALID:
                rows_valid += 1
            elif resultado["status"] == GastoImportRow.Status.DUPLICATE_ROW:
                rows_duplicate += 1
            else:
                rows_invalid += 1

        GastoImportCRUDService.actualizar_batch(
            batch,
            status=GastoImportBatch.Status.READY,
            rows_valid=rows_valid,
            rows_invalid=rows_invalid,
            rows_duplicate=rows_duplicate,
        )
        logger.info(
            "import_batch_validated",
            extra={
                "batch_uuid": str(batch.uuid),
                "rows_valid": rows_valid,
                "rows_invalid": rows_invalid,
                "rows_duplicate": rows_duplicate,
            },
        )
        return batch

    @staticmethod
    def _commit_row(row: GastoImportRow) -> None:
        """Procesa UNA fila VALID -- llama GastoBusinessService.procesar_gasto()
        COMPLETO (consecutivo + retenciones + Pull Model Contabilidad)."""
        normalized = dict(row.normalized_data or {})
        try:
            with transaction.atomic():
                ok, resultado, _code = GastoBusinessService.procesar_gasto(normalized)
        except Exception as exc:  # noqa: BLE001 -- aislar errores por fila, no tumbar el batch
            logger.exception("import_batch_commit_row_error", extra={"row_uuid": str(row.uuid)})
            GastoImportCRUDService.actualizar_row(
                row,
                status=GastoImportRow.Status.FAILED,
                error_code="unexpected_error",
                error_message=str(exc)[:500],
            )
            return

        if not ok:
            mensaje = resultado.get("message") if isinstance(resultado, dict) else str(resultado)
            GastoImportCRUDService.actualizar_row(
                row,
                status=GastoImportRow.Status.FAILED,
                error_code=resultado.get("error", "commit_error")
                if isinstance(resultado, dict)
                else "commit_error",
                error_message=str(mensaje)[:500],
            )
            return

        GastoImportCRUDService.actualizar_row(
            row, status=GastoImportRow.Status.CREATED, matched_documento=resultado
        )

    @staticmethod
    def commit_batch(batch: GastoImportBatch) -> GastoImportBatch:
        if batch.status != GastoImportBatch.Status.READY:
            raise GastoImportError(
                f"Este lote de importación está {_ETIQUETA_ESTADO_BATCH.get(batch.status, batch.status)} -- debe estar validado y listo antes de confirmar la importación."
            )

        GastoImportCRUDService.actualizar_batch(batch, status=GastoImportBatch.Status.PROCESSING)

        pending_rows = GastoImportRow.objects.filter(
            batch=batch, status=GastoImportRow.Status.VALID
        ).order_by("row_number")

        rows_created = rows_failed = 0
        for row in pending_rows.iterator():
            GastoImportBusinessService._commit_row(row)
            row.refresh_from_db(fields=["status"])
            if row.status == GastoImportRow.Status.CREATED:
                rows_created += 1
            elif row.status == GastoImportRow.Status.FAILED:
                rows_failed += 1

        final_status = (
            GastoImportBatch.Status.PARTIAL if rows_failed else GastoImportBatch.Status.COMPLETED
        )
        GastoImportCRUDService.actualizar_batch(
            batch,
            status=final_status,
            rows_created=batch.rows_created + rows_created,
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
