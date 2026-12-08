"""
ProveedorImportBusinessService -- orquestacion de la importacion masiva de
proveedores desde Excel/CSV.

PLAN_IMPORTAR_EXPORTAR_PROVEEDORES_EXCEL_CSV_LOOP.md. Mismo mirror que
`apps/empleados/services/import_batch_business_service.py`. Alcance
confirmado: solo alta del registro base Proveedor, SIN Representante
(`exigir_representante=False`, mismo criterio ya sancionado para creacion
automatizada en `resolver_o_crear_desde_factura_compra()`).

Flujo: preview_batch() (parsea+stage, PENDING) -> validate_batch()
(clasifica VALID/INVALID/DUPLICATE_ROW, nunca crea nada) -> commit_batch()
(UNICO punto que crea Proveedor, transaccion POR FILA, via
ProveedorBusinessService().crear_proveedor() ya existente).
"""

from __future__ import annotations

import hashlib
import logging
from typing import Any

from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone

from apps.core.tipos_suministro import TIPOS_SUMINISTRO, leer_tipos_suministro
from apps.proveedores.models import Proveedor, ProveedorImportBatch, ProveedorImportRow
from apps.proveedores.services.business_service import ProveedorBusinessService
from apps.proveedores.services.import_batch_crud_service import ProveedorImportCRUDService
from apps.proveedores.services.import_parser import (
    ProveedorImportParsingError,
    parsear_archivo,
)
from apps.proveedores.services.selectors import ProveedorSelector

logger = logging.getLogger("proveedores.import_batch")

_TIPO_PERSONA_VALIDOS = {c[0] for c in Proveedor.TIPO_PERSONA}
_TIPO_DOC_VALIDOS = {c[0] for c in Proveedor.TIPO_DOCUMENTO}
_REGIMEN_VALIDOS = {c[0] for c in Proveedor.REGIMEN}
_TIPO_CUENTA_VALIDOS = {c[0] for c in Proveedor.TIPO_CUENTA_BANCARIA}

_REQUIRED_FIELDS = ("tipo_documento", "numero_documento", "razon_social")

_ETIQUETA_CAMPO = {
    "tipo_documento": "Tipo Documento",
    "numero_documento": "Numero Documento",
    "razon_social": "Razon Social",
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


def _opciones_legibles(choices) -> str:
    return ", ".join(f"{codigo} ({nombre})" for codigo, nombre in choices)


class ProveedorImportError(Exception):
    """Error de orquestacion de la importacion (estado invalido, batch no encontrado, etc.)."""


def _validar_fila(raw: dict[str, Any]) -> dict[str, Any]:
    """Valida una fila cruda contra las reglas reales del modelo Proveedor.
    Retorna status/normalized_data/error_code/error_message. Solo lectura."""
    faltantes = [f for f in _REQUIRED_FIELDS if not (raw.get(f) or "").strip()]
    if faltantes:
        etiquetas = [_ETIQUETA_CAMPO.get(f, f) for f in faltantes]
        return {
            "status": ProveedorImportRow.Status.INVALID,
            "error_code": "campos_faltantes",
            "error_message": f"Faltan datos obligatorios: {', '.join(etiquetas)}.",
            "normalized_data": {},
        }

    tipo_documento = raw["tipo_documento"].strip().upper()
    if tipo_documento not in _TIPO_DOC_VALIDOS:
        return {
            "status": ProveedorImportRow.Status.INVALID,
            "error_code": "tipo_documento_invalido",
            "error_message": f"Tipo de Documento '{tipo_documento}' no es válido. Valores aceptados: {_opciones_legibles(Proveedor.TIPO_DOCUMENTO)}.",
            "normalized_data": {},
        }

    numero_documento = raw["numero_documento"].strip()
    razon_social = raw["razon_social"].strip()

    tipo_persona = (raw.get("tipo_persona") or "JURIDICA").strip().upper()
    if tipo_persona not in _TIPO_PERSONA_VALIDOS:
        return {
            "status": ProveedorImportRow.Status.INVALID,
            "error_code": "tipo_persona_invalido",
            "error_message": f"Tipo de Persona '{tipo_persona}' no es válido. Valores aceptados: {_opciones_legibles(Proveedor.TIPO_PERSONA)}.",
            "normalized_data": {},
        }

    regimen_tributario = (raw.get("regimen_tributario") or "ORDINARIO").strip().upper()
    if regimen_tributario not in _REGIMEN_VALIDOS:
        return {
            "status": ProveedorImportRow.Status.INVALID,
            "error_code": "regimen_tributario_invalido",
            "error_message": f"Regimen Tributario '{regimen_tributario}' no es válido. Valores aceptados: {_opciones_legibles(Proveedor.REGIMEN)}.",
            "normalized_data": {},
        }

    tipo_cuenta = (raw.get("tipo_cuenta") or "").strip().upper()
    if tipo_cuenta and tipo_cuenta not in _TIPO_CUENTA_VALIDOS:
        return {
            "status": ProveedorImportRow.Status.INVALID,
            "error_code": "tipo_cuenta_invalido",
            "error_message": f"Tipo de Cuenta '{tipo_cuenta}' no es válido. Valores aceptados: {_opciones_legibles(Proveedor.TIPO_CUENTA_BANCARIA)}.",
            "normalized_data": {},
        }

    email_contacto = (raw.get("email_contacto") or "").strip()
    if email_contacto:
        try:
            validate_email(email_contacto)
        except DjangoValidationError:
            return {
                "status": ProveedorImportRow.Status.INVALID,
                "error_code": "email_invalido",
                "error_message": f"El Email Contacto '{email_contacto}' no tiene un formato válido.",
                "normalized_data": {},
            }

    plazo_pago_raw = (raw.get("plazo_pago_dias") or "").strip()
    plazo_pago_dias = 30
    if plazo_pago_raw:
        try:
            plazo_pago_dias = int(plazo_pago_raw)
            if plazo_pago_dias < 0:
                raise ValueError
        except ValueError:
            return {
                "status": ProveedorImportRow.Status.INVALID,
                "error_code": "plazo_pago_invalido",
                "error_message": f"Plazo Pago Dias '{plazo_pago_raw}' debe ser un número entero positivo.",
                "normalized_data": {},
            }

    # Vacio = el proveedor queda «sin clasificar»; un valor desconocido no se adivina.
    try:
        tipos_suministro = leer_tipos_suministro(raw.get("tipos_suministro"))
    except ValueError as exc:
        return {
            "status": ProveedorImportRow.Status.INVALID,
            "error_code": "tipos_suministro_invalido",
            "error_message": f"{exc} Valores aceptados: {_opciones_legibles(TIPOS_SUMINISTRO)}.",
            "normalized_data": {},
        }

    # Duplicado -- pre-validado explicitamente para que el preview muestre
    # DUPLICATE_ROW antes de intentar crear (ProveedorBusinessService.
    # crear_proveedor() tambien lo valida internamente, pero se re-valida
    # aqui para la clasificacion visible en la tabla del wizard).
    if ProveedorSelector.existe_documento(tipo_documento, numero_documento):
        return {
            "status": ProveedorImportRow.Status.DUPLICATE_ROW,
            "error_code": "documento_duplicado",
            "error_message": f"Ya existe un proveedor con documento {tipo_documento} {numero_documento}.",
            "normalized_data": {},
        }

    normalized = {
        "tipo_persona": tipo_persona,
        "tipo_documento": tipo_documento,
        "numero_documento": numero_documento,
        "razon_social": razon_social,
        "nombre_comercial": (raw.get("nombre_comercial") or "").strip(),
        "regimen_tributario": regimen_tributario,
        "email_contacto": email_contacto,
        "telefono_contacto": (raw.get("telefono_contacto") or "").strip(),
        "direccion": (raw.get("direccion") or "").strip(),
        "ciudad": (raw.get("ciudad") or "").strip(),
        "departamento": (raw.get("departamento") or "").strip(),
        "plazo_pago_dias": plazo_pago_dias,
        "banco": (raw.get("banco") or "").strip(),
        "tipo_cuenta": tipo_cuenta,
        "numero_cuenta": (raw.get("numero_cuenta") or "").strip(),
        "tipos_suministro": tipos_suministro,
        "activo": True,
    }
    return {
        "status": ProveedorImportRow.Status.VALID,
        "error_code": "",
        "error_message": "",
        "normalized_data": normalized,
    }


class ProveedorImportBusinessService:
    @staticmethod
    def preview_batch(
        *, filename: str, content: bytes, created_by=None
    ) -> tuple[ProveedorImportBatch, bool]:
        sha256_hash = hashlib.sha256(content).hexdigest()
        formato = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""

        batch, created = ProveedorImportCRUDService.crear_o_recuperar_batch(
            filename=filename[:255] if filename else "proveedores",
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
        except ProveedorImportParsingError as exc:
            ProveedorImportCRUDService.actualizar_batch(
                batch,
                status=ProveedorImportBatch.Status.FAILED,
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
        ProveedorImportCRUDService.bulk_crear_rows(batch, rows_payload)
        ProveedorImportCRUDService.actualizar_batch(batch, rows_total=len(filas))

        logger.info(
            "import_batch_preview_ok",
            extra={"batch_uuid": str(batch.uuid), "row_count": len(filas)},
        )
        return batch, False

    @staticmethod
    def validate_batch(batch: ProveedorImportBatch) -> ProveedorImportBatch:
        if batch.status not in (
            ProveedorImportBatch.Status.PREVIEW,
            ProveedorImportBatch.Status.VALIDATING,
        ):
            raise ProveedorImportError(
                f"Este lote de importación ya está {_ETIQUETA_ESTADO_BATCH.get(batch.status, batch.status)} -- no se puede volver a validar."
            )

        ProveedorImportCRUDService.actualizar_batch(
            batch, status=ProveedorImportBatch.Status.VALIDATING
        )

        rows_valid = rows_invalid = rows_duplicate = 0
        rows = ProveedorImportRow.objects.filter(batch=batch).order_by("row_number")
        for row in rows.iterator():
            resultado = _validar_fila(row.raw_data or {})
            ProveedorImportCRUDService.actualizar_row(
                row,
                status=resultado["status"],
                normalized_data=resultado["normalized_data"],
                error_code=resultado["error_code"],
                error_message=resultado["error_message"],
            )
            if resultado["status"] == ProveedorImportRow.Status.VALID:
                rows_valid += 1
            elif resultado["status"] == ProveedorImportRow.Status.DUPLICATE_ROW:
                rows_duplicate += 1
            else:
                rows_invalid += 1

        ProveedorImportCRUDService.actualizar_batch(
            batch,
            status=ProveedorImportBatch.Status.READY,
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
    def _commit_row(row: ProveedorImportRow) -> None:
        normalized = dict(row.normalized_data or {})
        try:
            with transaction.atomic():
                proveedor = ProveedorBusinessService().crear_proveedor(
                    data=normalized, exigir_representante=False
                )
        except Exception as exc:  # noqa: BLE001 -- aislar errores por fila, no tumbar el batch
            logger.exception("import_batch_commit_row_error", extra={"row_uuid": str(row.uuid)})
            ProveedorImportCRUDService.actualizar_row(
                row,
                status=ProveedorImportRow.Status.FAILED,
                error_code="unexpected_error",
                error_message=str(exc)[:500],
            )
            return

        ProveedorImportCRUDService.actualizar_row(
            row, status=ProveedorImportRow.Status.CREATED, matched_proveedor=proveedor
        )

    @staticmethod
    def commit_batch(batch: ProveedorImportBatch) -> ProveedorImportBatch:
        if batch.status != ProveedorImportBatch.Status.READY:
            raise ProveedorImportError(
                f"Este lote de importación está {_ETIQUETA_ESTADO_BATCH.get(batch.status, batch.status)} -- debe estar validado y listo antes de confirmar la importación."
            )

        ProveedorImportCRUDService.actualizar_batch(
            batch, status=ProveedorImportBatch.Status.PROCESSING
        )

        pending_rows = ProveedorImportRow.objects.filter(
            batch=batch, status=ProveedorImportRow.Status.VALID
        ).order_by("row_number")

        rows_created = rows_failed = 0
        for row in pending_rows.iterator():
            ProveedorImportBusinessService._commit_row(row)
            row.refresh_from_db(fields=["status"])
            if row.status == ProveedorImportRow.Status.CREATED:
                rows_created += 1
            elif row.status == ProveedorImportRow.Status.FAILED:
                rows_failed += 1

        final_status = (
            ProveedorImportBatch.Status.PARTIAL if rows_failed else ProveedorImportBatch.Status.COMPLETED
        )
        ProveedorImportCRUDService.actualizar_batch(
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
