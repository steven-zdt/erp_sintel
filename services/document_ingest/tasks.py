"""
Tareas Celery para procesamiento asíncrono de documentos.

WARNING: PRINCIPIOS:
- Agnóstico: Retorna DTO serializable (sin acoplar a modelos de negocio)
- Soporta múltiples formatos: XML, PDF, XLS/XLSX, CSV, TXT
- Nombre canónico (dotted path) para evitar "unregistered task"

WARNING: v2.36: Migrado desde apps/services/xml_ingest/tasks.py
WARNING: v2.61.2: Agregada tarea para batch upload de facturas
"""

import base64
import logging
import time
from typing import Any

from celery import shared_task
from celery.result import AsyncResult
from django.conf import settings

from services.document_ingest.ingest_service import ingest_document

log_task = logging.getLogger("services.document_ingest")


def _safe_len(v):
    """Helper para obtener longitud segura."""
    try:
        return len(v) if v else 0
    except (TypeError, AttributeError):
        return 0


@shared_task(name="services.document_ingest.tasks.document_ingest_task")
def document_ingest_task(
    file_b64: str, filename: str | None = None
) -> dict[str, Any]:
    """
    Nombre canónico (dotted path) para evitar 'unregistered task'.

    WARNING: v2.36: Migrado desde xml_ingest_task para usar pipeline universal.
    WARNING: NORMALIZACIÓN: Logging estructurado con inicio, duración y resultado.

    Args:
        file_b64: Archivo codificado en base64
        filename: Nombre del archivo (opcional, para detección de tipo)

    Returns:
        Dict serializable con estructura del pipeline universal: {"persisted": bool, "dto": {...}, "id": int, ...}
    """
    t0 = time.monotonic()
    size_b64 = _safe_len(file_b64)

    try:
        log_task.info(
            "document_ingest_task start",
            extra={
                "size_b64": size_b64,
                "upload_filename": filename,
            },
        )

        file_bytes = base64.b64decode(file_b64.encode("utf-8"))
        result, status_code = ingest_document(
            content=file_bytes, filename=filename, preview=False, async_mode=False
        )

        # El pipeline universal retorna {"persisted": bool, "dto": {...}, "id": int, ...}
        # Mantenemos este formato para consistencia

        dt = time.monotonic() - t0
        log_task.info(
            "document_ingest_task done",
            extra={
                "elapsed_s": round(dt, 3),
                "persisted": result.get("persisted", False),
                "status_code": status_code,
            },
        )
        return result
    except Exception:
        dt = time.monotonic() - t0
        log_task.exception(
            "document_ingest_task error",
            extra={"elapsed_s": round(dt, 3)},
        )
        raise


@shared_task(name="services.document_ingest.tasks.batch_upload_facturas_task")
def batch_upload_facturas_task(
    files_data: list[dict[str, str]], started_by_id: int | None = None
) -> dict[str, Any]:
    """
    WARNING: v2.61.2: Tarea Celery para procesamiento asíncrono de carga masiva de facturas.

    Procesa múltiples archivos XML UBL en una sola tarea Celery, ideal para cuando los usuarios
    cargan el historial del mes (más de 10 archivos).

    Args:
        files_data: Lista de diccionarios con {"filename": str, "content_b64": str}
        started_by_id: ID del usuario que inició la carga (opcional)

    Returns:
        Dict con resumen: {"creados": X, "duplicados": Y, "errores": Z, "resultados": [...]}
    """
    t0 = time.monotonic()

    try:
        log_task.info(
            "batch_upload_facturas_task start",
            extra={
                "total_files": len(files_data),
                "started_by_id": started_by_id,
            },
        )

        # WARNING: IMPORT LAZY: evita ciclo services <-> apps.facturas
        from apps.facturas.models import Factura
        from apps.facturas.services import importar_documento
        from apps.facturas.utils.ubl_parser import fast_get_cufe

        resultados = []
        creados = 0
        duplicados = 0
        errores = 0

        for idx, file_data in enumerate(files_data, 1):
            filename = file_data.get("filename", f"file_{idx}.xml")
            content_b64 = file_data.get("content_b64", "")

            try:
                # Decodificar archivo desde base64
                file_bytes = base64.b64decode(content_b64.encode("utf-8"))
                len(file_bytes)

                # WARNING: v2.61.2: PRE-VALIDACIÓN DE IDEMPOTENCIA (La "Vía Rápida")
                cufe_rapido = fast_get_cufe(file_bytes)

                if cufe_rapido:
                    factura_existente = Factura.objects.filter(cufe=cufe_rapido).first()
                    if factura_existente:
                        # Duplicado detectado sin parsing completo
                        resultados.append(
                            {
                                "filename": filename,
                                "status": "duplicate",
                                "factura_id": factura_existente.id,
                                "numero": factura_existente.numero,
                                "cufe": cufe_rapido,
                            }
                        )
                        duplicados += 1
                        continue

                # Procesar archivo normalmente
                payload, code = importar_documento(
                    file_bytes=file_bytes, filename=filename, preview=False, async_mode=False
                )

                if code == 201:
                    creados += 1
                    resultados.append(
                        {
                            "filename": filename,
                            "status": "created",
                            "factura_id": payload.get("id"),
                            "numero": payload.get("numero"),
                        }
                    )
                elif code == 200:
                    duplicados += 1
                    resultados.append(
                        {
                            "filename": filename,
                            "status": "duplicate",
                            "factura_id": payload.get("id"),
                            "numero": payload.get("numero"),
                        }
                    )
                else:
                    errores += 1
                    resultados.append(
                        {
                            "filename": filename,
                            "status": "error",
                            "error": payload.get("error", "unknown")
                            if isinstance(payload, dict)
                            else "unknown",
                            "message": payload.get("message", "Error desconocido")
                            if isinstance(payload, dict)
                            else str(payload),
                        }
                    )

            except Exception as e:
                errores += 1
                resultados.append(
                    {
                        "filename": filename,
                        "status": "error",
                        "error": "exception",
                        "message": str(e),
                    }
                )
                log_task.warning(
                    "batch_upload_facturas_task error processing file",
                    extra={
                        "filename": filename,
                        "file_index": idx,
                        "error": str(e),
                    },
                )

        dt = time.monotonic() - t0
        summary = {
            "creados": creados,
            "duplicados": duplicados,
            "errores": errores,
            "total": len(files_data),
            "resultados": resultados,
        }

        log_task.info(
            "batch_upload_facturas_task completed",
            extra={
                "elapsed_s": round(dt, 3),
                "total": len(files_data),
                "creados": creados,
                "duplicados": duplicados,
                "errores": errores,
            },
        )

        return summary

    except Exception:
        dt = time.monotonic() - t0
        log_task.exception(
            "batch_upload_facturas_task error",
            extra={"elapsed_s": round(dt, 3)},
        )
        raise


def get_task_status(task_id: str, request=None) -> tuple[dict[str, Any], int]:
    """
    Devuelve un JSON apto para UI:
      - state: PENDING | STARTED | SUCCESS | FAILURE | UNKNOWN
      - result: payload si SUCCESS
      - error_code/message/hint cuando hay problemas
    Nunca levanta excepción; siempre retorna (payload, 200).

    WARNING: v2.36: Migrado desde apps/services/xml_ingest/service.py
    WARNING: NORMALIZACIÓN: Acepta request opcional para extraer contexto (request_id).

    Args:
        task_id: ID de la tarea Celery
        request: Request opcional para contexto de logging

    Returns:
        Tuple (payload, status_code) donde payload tiene estructura:
        {
            "state": "PENDING" | "STARTED" | "SUCCESS" | "FAILURE" | "UNKNOWN",
            "result": {...} si SUCCESS,
            "error_code": str si FAILURE,
            "message": str si hay error,
            "hint": str opcional
        }
    """
    # WARNING: NORMALIZACIÓN: Extraer contexto de logging
    rid = "-"
    if request:
        rid = getattr(request, "META", {}).get("REQUEST_ID", "-")
    else:
        # Intentar obtener desde connection si está disponible
        rid = getattr(settings, "REQUEST_ID", "-")

    try:
        task = AsyncResult(task_id)
        state = task.state or "PENDING"

        payload = {
            "state": state,
        }

        if state == "SUCCESS":
            payload["result"] = task.result
        elif state == "FAILURE":
            payload["error_code"] = "task_failed"
            payload["message"] = str(task.info) if task.info else "Tarea falló"
            payload["hint"] = "Revisar logs del worker para más detalles"
        elif state in ("PENDING", "STARTED"):
            payload["message"] = f"Tarea en estado: {state}"
        else:
            payload["state"] = "UNKNOWN"
            payload["message"] = f"Estado desconocido: {state}"

        log_task.info(
            "task_status_queried",
            extra={"request_id": rid, "task_id": task_id, "state": state},
        )

        return payload, 200
    except Exception as e:
        log_task.exception(
            "task_status_error",
            extra={"request_id": rid, "task_id": task_id},
        )
        return {
            "state": "UNKNOWN",
            "error_code": "query_error",
            "message": f"Error al consultar estado de tarea: {str(e)}",
        }, 200
