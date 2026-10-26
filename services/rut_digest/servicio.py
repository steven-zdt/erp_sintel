"""
Servicio RUT Digest: de bytes de un PDF a resultado normalizado.

    from services.rut_digest.servicio import digest_rut
    resultado = digest_rut(pdf_bytes)            # usa el motor RapidOCR (venv aparte)
    resultado.estado / resultado.datos / resultado.errores / resultado.advertencias

Errores controlados (RutDigestError): PdfInvalidoError (400), NoEsRutError (422), OcrNoDisponibleError (503).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from .contracts import PdfInvalidoError, ResultadoRut
from .motor_rapidocr import MotorRapidOcr, guardar_temporal
from .motor_remoto import MotorRemoto
from .parser_ocr import interpretar

TAMANO_MAXIMO = 10 * 1024 * 1024
PAGINAS_DEL_FORMULARIO = [
    1,
    2,
    3,
    4,
]  # hojas con casillas en el RUT: portada, identificacion, ..., representacion


def validar_pdf(contenido: bytes) -> None:
    if not contenido or not contenido.lstrip()[:5] == b"%PDF-":
        raise PdfInvalidoError("el archivo no es un PDF")
    if len(contenido) > TAMANO_MAXIMO:
        raise PdfInvalidoError(f"el PDF supera el maximo de {TAMANO_MAXIMO // (1024 * 1024)} MB")


def motor_por_defecto() -> MotorRapidOcr | MotorRemoto:
    """Contenedor `ocr` si hay RUT_OCR_URL (stack Docker); si no, el venv local `.venv-ocr` (Windows/dev)."""
    return MotorRemoto() if os.environ.get("RUT_OCR_URL") else MotorRapidOcr()


def digest_ruta(ruta: Path, motor: MotorRapidOcr | MotorRemoto | None = None) -> ResultadoRut:
    motor = motor or motor_por_defecto()
    try:
        paginas = motor.paginas(ruta, PAGINAS_DEL_FORMULARIO)

        def leer_zonas(zonas: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
            return motor.zonas(ruta, zonas)

        return interpretar(paginas, leer_zonas)
    finally:
        liberar = getattr(motor, "liberar", None)
        if liberar:
            liberar(ruta)  # el motor remoto borra el PDF del servidor OCR


def digest_rut(contenido: bytes, motor: MotorRapidOcr | MotorRemoto | None = None) -> ResultadoRut:
    validar_pdf(contenido)
    ruta = guardar_temporal(contenido)
    try:
        return digest_ruta(ruta, motor)
    finally:
        ruta.unlink(missing_ok=True)
