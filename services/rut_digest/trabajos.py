"""
Trabajos de digestion de RUT (el OCR tarda ~2 min por documento: se ejecuta en segundo plano).

Estado y resultado viven en la cache de Django (Redis en Docker, locmem en dev/tests) con TTL de 1 hora. El PDF
tambien viaja por la cache (no por el disco): en Docker `web` y `worker` son contenedores distintos y no comparten
archivos temporales; quien procesa lo escribe a un temporal propio y lo borra al terminar. La clave del trabajo es
un uuid no adivinable y se asocia al usuario que lo pidio: otro usuario recibe 404.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from celery import shared_task
from django.core.cache import cache

from .contracts import ResultadoRut, RutDigestError
from .mapeo import sugerencia_cliente, sugerencia_empresa, sugerencia_proveedor
from .motor_rapidocr import guardar_temporal
from .servicio import digest_ruta

logger = logging.getLogger("services.rut_digest")
TTL = 3600
PENDIENTE, PROCESANDO, LISTO, FALLIDO = "PENDIENTE", "PROCESANDO", "LISTO", "FALLIDO"


def _clave(job_id: str) -> str:
    return f"rut_digest:{job_id}"


def _clave_pdf(job_id: str) -> str:
    return f"rut_digest:pdf:{job_id}"


def crear_trabajo(usuario_id: int, contenido: bytes, archivo_rut_uuid: str = "") -> str:
    """Registra el trabajo y deja el PDF en la cache para quien lo procese (web en modo sync o el worker).

    `archivo_rut_uuid` es el registro del PDF guardado para soporte (lo crea quien llama); se devuelve tal cual
    en cada respuesta del trabajo para que el formulario lo envie al guardar."""
    job_id = str(uuid.uuid4())
    cache.set(_clave_pdf(job_id), contenido, TTL)
    cache.set(
        _clave(job_id),
        {"estado": PENDIENTE, "usuario_id": usuario_id, "archivo_rut_uuid": archivo_rut_uuid},
        TTL,
    )
    return job_id


def descartar_trabajo(job_id: str) -> None:
    cache.delete_many([_clave(job_id), _clave_pdf(job_id)])


def leer_trabajo(job_id: str, usuario_id: int) -> dict[str, Any] | None:
    """El trabajo solo es visible para quien lo creo."""
    trabajo = cache.get(_clave(job_id))
    return trabajo if trabajo and trabajo.get("usuario_id") == usuario_id else None


def _guardar(job_id: str, base: dict[str, Any], **cambios: Any) -> dict[str, Any]:
    nuevo = {**base, **cambios}
    cache.set(_clave(job_id), nuevo, TTL)
    return nuevo


def resultado_a_dict(r: ResultadoRut) -> dict[str, Any]:
    return {
        "estado_digest": r.estado.value,
        "datos": r.datos,
        "sugerencia_cliente": sugerencia_cliente(r.datos),
        "sugerencia_proveedor": sugerencia_proveedor(r.datos),
        "sugerencia_empresa": sugerencia_empresa(r.datos),
        "errores": r.errores,
        "advertencias": r.advertencias,
    }


def ejecutar(job_id: str) -> dict[str, Any]:
    """Procesa el PDF del trabajo y deja el resultado en la cache. Lo usan la tarea Celery y el modo sincrono."""
    base = cache.get(_clave(job_id)) or {}
    _guardar(job_id, base, estado=PROCESANDO)
    contenido = cache.get(_clave_pdf(job_id))
    if contenido is None:
        return _guardar(
            job_id,
            base,
            estado=FALLIDO,
            error={
                "codigo": "trabajo_no_encontrado",
                "mensaje": "el documento expiro o no llego",
                "http": 404,
            },
        )
    ruta = guardar_temporal(contenido)
    try:
        resultado = digest_ruta(ruta)
        return _guardar(job_id, base, estado=LISTO, resultado=resultado_a_dict(resultado))
    except RutDigestError as exc:
        return _guardar(
            job_id,
            base,
            estado=FALLIDO,
            error={"codigo": exc.codigo, "mensaje": str(exc), "http": exc.http_status},
        )
    except Exception:  # noqa: BLE001 - nada debe quedar en PROCESANDO para siempre
        logger.exception("rut_digest.error_inesperado", extra={"job_id": job_id})
        return _guardar(
            job_id,
            base,
            estado=FALLIDO,
            error={"codigo": "error_interno", "mensaje": "error inesperado", "http": 500},
        )
    finally:
        ruta.unlink(missing_ok=True)
        cache.delete(_clave_pdf(job_id))  # el PDF no se conserva una vez leido


@shared_task(name="services.rut_digest.digest_rut_task", ignore_result=True)
def digest_rut_task(job_id: str) -> None:
    ejecutar(job_id)
