"""
EmpleadoImportBusinessService -- orquestacion de la importacion masiva de
empleados desde Excel/CSV.

PLAN_IMPORTAR_EXPORTAR_EMPLEADOS_EXCEL_CSV_LOOP.md (LOOP 2-4). Alcance
confirmado por el usuario: solo alta del registro BASE de Empleado -- sin
Contrato/Devengo/PeriodoNomina.

Flujo (mismo patron que facturas/import_batch_business_service.py):
    Excel/CSV
        -> preview_batch()   parsea + crea batch+filas en PENDING, NINGUN
                              Empleado se crea todavia
        -> validate_batch()  valida cada fila (campos obligatorios,
                              catalogos EPS/AFP/ARL, email, fecha,
                              duplicado contra Empleado real,
                              Sede/Area por nombre) -> VALID/INVALID/
                              DUPLICATE_ROW. Sigue sin crear ningun
                              Empleado.
        -> commit_batch()    SOLO aqui se crea un Empleado real, y SOLO
                              para filas VALID -- via
                              EmpleadoBusinessService.crear_empleado(),
                              el mismo codepath que usa el formulario
                              manual. Nunca se duplica esa logica aqui.

Nunca crea Contrato/Devengo/PeriodoNomina, nunca asigna ResolucionDIAN,
nunca sube foto, nunca actualiza un Empleado existente (esto es ALTA, no
UPSERT) -- ver seccion 6 del plan.
"""

from __future__ import annotations

import hashlib
import logging
from datetime import date, datetime
from typing import Any

from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_date

from apps.empleados.choices import AFP_CHOICES, ARL_CHOICES, EPS_CHOICES, RIESGO_ARL_CHOICES
from apps.empleados.models import Empleado, EmpleadoImportBatch, EmpleadoImportRow
from apps.empleados.services.business_service import EmpleadoBusinessService
from apps.empleados.services.import_batch_crud_service import EmpleadoImportCRUDService
from apps.empleados.services.import_parser import EmpleadoImportParsingError, parsear_archivo
from apps.empresa.models import Area, Sede

logger = logging.getLogger("empleados.import_batch")

_TIPO_DOC_VALIDOS = {c[0] for c in Empleado.TIPO_DOC}
_EPS_VALIDOS = {c[0] for c in EPS_CHOICES}
_AFP_VALIDOS = {c[0] for c in AFP_CHOICES}
_ARL_VALIDOS = {c[0] for c in ARL_CHOICES}
_RIESGO_VALIDOS = {c[0] for c in RIESGO_ARL_CHOICES}

_REQUIRED_FIELDS = (
    "tipo_documento",
    "numero_documento",
    "primer_nombre",
    "primer_apellido",
    "email",
    "fecha_ingreso",
    "eps",
    "afp",
    "arl",
)

# Etiquetas en lenguaje de negocio para los campos internos -- un usuario
# llenando un Excel nunca debe leer "tipo_documento" en un mensaje de
# error, debe leer "Tipo Documento" (el encabezado real de la plantilla).
_ETIQUETA_CAMPO = {
    "tipo_documento": "Tipo Documento",
    "numero_documento": "Numero Documento",
    "primer_nombre": "Primer Nombre",
    "primer_apellido": "Primer Apellido",
    "email": "Email",
    "fecha_ingreso": "Fecha Ingreso",
    "eps": "EPS",
    "afp": "AFP",
    "arl": "ARL",
}

# Estados internos de EmpleadoImportBatch -> texto que puede leer el
# usuario final (el frontend no debe mostrar el valor crudo del enum).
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
    """'EPS001 (Nueva EPS), EPS002 (Salud Total), ...' -- mas util para
    quien esta llenando un Excel que un repr de lista Python cruda."""
    return ", ".join(f"{codigo} ({nombre})" for codigo, nombre in choices)


class EmpleadoImportError(Exception):
    """Error de orquestacion de la importacion (estado invalido, batch no encontrado, etc.)."""


def _parsear_fecha(valor: str) -> date | None:
    """Acepta YYYY-MM-DD (ISO) y DD/MM/YYYY -- mismos 2 formatos que ya
    documenta el plan (seccion 2.2 punto 4)."""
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


def _resolver_sede_o_area(modelo, nombre: str):
    """Busca Sede/Area por nombre exacto (case-insensitive). NUNCA autocrea
    una nueva -- un typo debe marcar la fila INVALID, no generar una sede
    fantasma (plan, seccion 2.2 punto 6)."""
    nombre = (nombre or "").strip()
    if not nombre:
        return None, None  # vacio es valido -- sede/area son opcionales
    matches = list(
        modelo.objects.filter(nombre__iexact=nombre).only("id", "nombre")[
            :2
        ]
    )
    if not matches:
        return None, f"'{nombre}' no existe -- créela primero en Configuración antes de importar."
    if len(matches) > 1:
        return None, f"'{nombre}' es ambiguo -- hay mas de una con ese nombre exacto."
    return matches[0], None


def _validar_fila(raw: dict[str, Any]) -> dict[str, Any]:
    """
    Valida una fila cruda contra las reglas reales del modelo Empleado.
    Retorna un dict con: status, normalized_data, error_code, error_message.
    Solo lectura (puede consultar Empleado/Sede/Area, nunca escribe).
    """
    faltantes = [f for f in _REQUIRED_FIELDS if not (raw.get(f) or "").strip()]
    if faltantes:
        etiquetas = [_ETIQUETA_CAMPO.get(f, f) for f in faltantes]
        return {
            "status": EmpleadoImportRow.Status.INVALID,
            "error_code": "campos_faltantes",
            "error_message": f"Faltan datos obligatorios: {', '.join(etiquetas)}.",
            "normalized_data": {},
        }

    tipo_documento = raw["tipo_documento"].strip().upper()
    if tipo_documento not in _TIPO_DOC_VALIDOS:
        return {
            "status": EmpleadoImportRow.Status.INVALID,
            "error_code": "tipo_documento_invalido",
            "error_message": f"Tipo de Documento '{tipo_documento}' no es válido. Valores aceptados: {_opciones_legibles(Empleado.TIPO_DOC)}.",
            "normalized_data": {},
        }

    numero_documento = raw["numero_documento"].strip()

    eps = raw["eps"].strip().upper()
    if eps not in _EPS_VALIDOS:
        return {
            "status": EmpleadoImportRow.Status.INVALID,
            "error_code": "eps_invalida",
            "error_message": f"El código de EPS '{eps}' no es válido. Valores aceptados: {_opciones_legibles(EPS_CHOICES)}.",
            "normalized_data": {},
        }

    afp = raw["afp"].strip().upper()
    if afp not in _AFP_VALIDOS:
        return {
            "status": EmpleadoImportRow.Status.INVALID,
            "error_code": "afp_invalida",
            "error_message": f"El código de AFP '{afp}' no es válido. Valores aceptados: {_opciones_legibles(AFP_CHOICES)}.",
            "normalized_data": {},
        }

    arl = raw["arl"].strip().upper()
    if arl not in _ARL_VALIDOS:
        return {
            "status": EmpleadoImportRow.Status.INVALID,
            "error_code": "arl_invalida",
            "error_message": f"El código de ARL '{arl}' no es válido. Valores aceptados: {_opciones_legibles(ARL_CHOICES)}.",
            "normalized_data": {},
        }

    nivel_riesgo_arl = (raw.get("nivel_riesgo_arl") or "I").strip().upper()
    if nivel_riesgo_arl not in _RIESGO_VALIDOS:
        return {
            "status": EmpleadoImportRow.Status.INVALID,
            "error_code": "nivel_riesgo_arl_invalido",
            "error_message": f"El Nivel de Riesgo ARL '{nivel_riesgo_arl}' no es válido. Valores aceptados: {_opciones_legibles(RIESGO_ARL_CHOICES)}.",
            "normalized_data": {},
        }

    try:
        validate_email(raw["email"].strip())
    except DjangoValidationError:
        return {
            "status": EmpleadoImportRow.Status.INVALID,
            "error_code": "email_invalido",
            "error_message": f"El Email '{raw['email']}' no tiene un formato válido.",
            "normalized_data": {},
        }

    fecha_ingreso = _parsear_fecha(raw["fecha_ingreso"])
    if not fecha_ingreso:
        return {
            "status": EmpleadoImportRow.Status.INVALID,
            "error_code": "fecha_ingreso_invalida",
            "error_message": f"La Fecha Ingreso '{raw['fecha_ingreso']}' no se pudo interpretar. Use el formato DD/MM/AAAA o AAAA-MM-DD.",
            "normalized_data": {},
        }

    # Duplicado -- el UNICO punto donde se pre-valida contra la BD real,
    # exactamente porque EmpleadoCRUDService.crear_empleado() no lo hace
    # por si mismo (ver investigacion del plan, seccion 1.2).
    ya_existe = Empleado.objects.filter(
        tipo_documento=tipo_documento, numero_documento=numero_documento
    ).exists()
    if ya_existe:
        return {
            "status": EmpleadoImportRow.Status.DUPLICATE_ROW,
            "error_code": "documento_duplicado",
            "error_message": f"Ya existe un empleado con documento {tipo_documento} {numero_documento}.",
            "normalized_data": {},
        }

    sede, error_sede = _resolver_sede_o_area(Sede, raw.get("sede", ""))
    if error_sede:
        return {
            "status": EmpleadoImportRow.Status.INVALID,
            "error_code": "sede_invalida",
            "error_message": f"Sede: {error_sede}",
            "normalized_data": {},
        }

    area, error_area = _resolver_sede_o_area(Area, raw.get("area", ""))
    if error_area:
        return {
            "status": EmpleadoImportRow.Status.INVALID,
            "error_code": "area_invalida",
            "error_message": f"Area: {error_area}",
            "normalized_data": {},
        }

    normalized = {
        "tipo_documento": tipo_documento,
        "numero_documento": numero_documento,
        "primer_nombre": raw["primer_nombre"].strip(),
        "segundo_nombre": (raw.get("segundo_nombre") or "").strip(),
        "primer_apellido": raw["primer_apellido"].strip(),
        "segundo_apellido": (raw.get("segundo_apellido") or "").strip(),
        "email": raw["email"].strip(),
        "telefono": (raw.get("telefono") or "").strip(),
        "eps": eps,
        "afp": afp,
        "arl": arl,
        "nivel_riesgo_arl": nivel_riesgo_arl,
        # Riesgo R4 del plan: el import NUNCA crea un empleado que no sea
        # ACTIVO -- retirar tiene su propio flujo de negocio obligatorio
        # (EmpleadoBusinessService.retirar_empleado()) que esto no puede
        # saltarse.
        "estado": "ACTIVO",
        "fecha_ingreso": fecha_ingreso.isoformat(),
    }
    if sede:
        normalized["sede_id"] = sede.id
    if area:
        normalized["area_id"] = area.id
    return {
        "status": EmpleadoImportRow.Status.VALID,
        "error_code": "",
        "error_message": "",
        "normalized_data": normalized,
    }


class EmpleadoImportBusinessService:
    # ── LOOP 2: preview (parsear + stage, SIN crear Empleado) ──────────

    @staticmethod
    def preview_batch(
        *, filename: str, content: bytes, created_by=None
    ) -> tuple[EmpleadoImportBatch, bool]:
        """
        Parsea el archivo y crea (o recupera) el EmpleadoImportBatch + sus
        EmpleadoImportRow en estado PENDING. No crea ningun Empleado.

        Returns:
            (batch, was_reused) -- was_reused=True si ya existia un batch
            con el mismo (sha256) y se devolvio ese en su lugar
            SIN volver a parsear ni duplicar filas.
        """
        sha256_hash = hashlib.sha256(content).hexdigest()
        formato = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""

        batch, created = EmpleadoImportCRUDService.crear_o_recuperar_batch(
            filename=filename[:255] if filename else "empleados",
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
        except EmpleadoImportParsingError as exc:
            EmpleadoImportCRUDService.actualizar_batch(
                batch,
                status=EmpleadoImportBatch.Status.FAILED,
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
        EmpleadoImportCRUDService.bulk_crear_rows(batch, rows_payload)
        EmpleadoImportCRUDService.actualizar_batch(batch, rows_total=len(filas))

        logger.info(
            "import_batch_preview_ok",
            extra={"batch_uuid": str(batch.uuid), "row_count": len(filas)},
        )
        return batch, False

    # ── LOOP 3: validate (clasificacion, SIN crear Empleado) ───────────

    @staticmethod
    def validate_batch(batch: EmpleadoImportBatch) -> EmpleadoImportBatch:
        """
        Ejecuta la validacion de TODAS las filas PENDING del batch. No
        crea ningun Empleado -- eso ocurre unicamente en commit_batch().
        """
        if batch.status not in (
            EmpleadoImportBatch.Status.PREVIEW,
            EmpleadoImportBatch.Status.VALIDATING,
        ):
            raise EmpleadoImportError(
                f"Este lote de importación ya está {_ETIQUETA_ESTADO_BATCH.get(batch.status, batch.status)} -- no se puede volver a validar."
            )

        EmpleadoImportCRUDService.actualizar_batch(
            batch, status=EmpleadoImportBatch.Status.VALIDATING
        )

        rows_valid = rows_invalid = rows_duplicate = 0
        rows = EmpleadoImportRow.objects.filter(batch=batch).order_by("row_number")
        for row in rows.iterator():
            resultado = _validar_fila(row.raw_data or {})
            EmpleadoImportCRUDService.actualizar_row(
                row,
                status=resultado["status"],
                normalized_data=resultado["normalized_data"],
                error_code=resultado["error_code"],
                error_message=resultado["error_message"],
            )
            if resultado["status"] == EmpleadoImportRow.Status.VALID:
                rows_valid += 1
            elif resultado["status"] == EmpleadoImportRow.Status.DUPLICATE_ROW:
                rows_duplicate += 1
            else:
                rows_invalid += 1

        EmpleadoImportCRUDService.actualizar_batch(
            batch,
            status=EmpleadoImportBatch.Status.READY,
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

    # ── LOOP 4: commit (unico punto donde se puede crear un Empleado) ──

    @staticmethod
    def _commit_row(row: EmpleadoImportRow) -> None:
        """Procesa UNA fila VALID -- crea el Empleado o marca FAILED.
        Transaccion por fila (no por batch): un error aislado no debe
        revertir las filas ya creadas antes de el."""
        normalized = dict(row.normalized_data or {})

        try:
            with transaction.atomic():
                empleado = EmpleadoBusinessService.crear_empleado(normalized)
        except Exception as exc:  # noqa: BLE001 -- aislar errores por fila, no tumbar el batch
            logger.exception("import_batch_commit_row_error", extra={"row_uuid": str(row.uuid)})
            EmpleadoImportCRUDService.actualizar_row(
                row,
                status=EmpleadoImportRow.Status.FAILED,
                error_code="unexpected_error",
                error_message=str(exc)[:500],
            )
            return

        EmpleadoImportCRUDService.actualizar_row(
            row, status=EmpleadoImportRow.Status.CREATED, matched_empleado=empleado
        )

    @staticmethod
    def commit_batch(batch: EmpleadoImportBatch) -> EmpleadoImportBatch:
        """
        Ejecuta la persistencia real: SOLO las filas VALID generan un
        Empleado nuevo. Las filas INVALID/DUPLICATE_ROW no se tocan aqui
        -- ya quedaron clasificadas en validate_batch().
        """
        if batch.status != EmpleadoImportBatch.Status.READY:
            raise EmpleadoImportError(
                f"Este lote de importación está {_ETIQUETA_ESTADO_BATCH.get(batch.status, batch.status)} -- debe estar validado y listo antes de confirmar la importación."
            )

        EmpleadoImportCRUDService.actualizar_batch(
            batch, status=EmpleadoImportBatch.Status.PROCESSING
        )

        pending_rows = EmpleadoImportRow.objects.filter(
            batch=batch, status=EmpleadoImportRow.Status.VALID
        ).order_by("row_number")

        rows_created = rows_failed = 0
        for row in pending_rows.iterator():
            EmpleadoImportBusinessService._commit_row(row)
            row.refresh_from_db(fields=["status"])
            if row.status == EmpleadoImportRow.Status.CREATED:
                rows_created += 1
            elif row.status == EmpleadoImportRow.Status.FAILED:
                rows_failed += 1

        final_status = (
            EmpleadoImportBatch.Status.PARTIAL if rows_failed else EmpleadoImportBatch.Status.COMPLETED
        )
        EmpleadoImportCRUDService.actualizar_batch(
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
