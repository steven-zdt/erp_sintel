"""
Trabajos de digestion de RUT (el OCR tarda ~2 min por documento: se ejecuta en segundo plano).

Estado y resultado viven en la cache de Django (Redis en Docker, locmem en dev/tests) con TTL de 1 hora; el PDF
se guarda en un archivo temporal que la tarea borra al terminar. La clave del trabajo es un uuid no adivinable
y se asocia al usuario que lo pidio: otro usuario recibe 404.
"""

from __future__ import annotations

import logging
import uuid
from pathlib import Path
from typing import Any

from celery import shared_task
from django.core.cache import cache

from .contracts import ResultadoRut, RutDigestError
from .mapeo import sugerencia_cliente, sugerencia_proveedor
from .servicio import digest_ruta

logger = logging.getLogger("services.rut_digest")
TTL = 3600
PENDIENTE, PROCESANDO, LISTO, FALLIDO = "PENDIENTE", "PROCESANDO", "LISTO", "FALLIDO"


def _clave(job_id: str) -> str:
    return f"rut_digest:{job_id}"


def crear_trabajo(usuario_id: int) -> str:
    job_id = str(uuid.uuid4())
    cache.set(_clave(job_id), {"estado": PENDIENTE, "usuario_id": usuario_id}, TTL)
    return job_id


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
        "errores": r.errores,
        "advertencias": r.advertencias,
    }


def ejecutar(job_id: str, ruta: str) -> dict[str, Any]:
    """Procesa el PDF y deja el resultado en la cache. Reutilizado por la tarea Celery y por el modo sincrono."""
    base = cache.get(_clave(job_id)) or {}
    _guardar(job_id, base, estado=PROCESANDO)
    try:
        resultado = digest_ruta(Path(ruta))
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
        Path(ruta).unlink(missing_ok=True)


@shared_task(name="services.rut_digest.digest_rut_task", ignore_result=True)
def digest_rut_task(job_id: str, ruta: str) -> None:
    ejecutar(job_id, ruta)
