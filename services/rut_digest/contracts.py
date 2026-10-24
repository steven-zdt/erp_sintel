"""
Contrato del servicio RUT Digest: entra un PDF (bytes), sale un resultado normalizado.

Sin dependencias de Django ni de los modelos del ERP: lo consumen la API del ERP, el handler de
document_intake y, si se despliega, un microservicio independiente.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Any, Protocol

ESQUEMA_VERSION = "1.0"


class EstadoDigest(enum.StrEnum):
    OK = "OK"
    REQUIERE_REVISION = "REQUIERE_REVISION"
    INVALIDO = "INVALIDO"


class RutDigestError(Exception):
    """Base de los errores del servicio; `codigo` es estable y lo usa la API (HTTP 4xx/5xx)."""

    codigo = "rut_digest_error"
    http_status = 500


class PdfInvalidoError(RutDigestError):
    codigo = "pdf_invalido"
    http_status = 400


class NoEsRutError(RutDigestError):
    codigo = "no_es_rut"
    http_status = 422


class OcrNoDisponibleError(RutDigestError):
    codigo = "ocr_no_disponible"
    http_status = 503


@dataclass
class ResultadoRut:
    """Resultado normalizado (esquema 1.0). `datos` sigue el JSON Schema de `esquema.py`."""

    datos: dict[str, Any]
    estado: EstadoDigest
    confianza: dict[str, float] = field(default_factory=dict)
    errores: list[str] = field(default_factory=list)
    advertencias: list[str] = field(default_factory=list)


class MotorOcr(Protocol):
    """Adaptador del motor de OCR (Tesseract u otro). Se inyecta; la libreria no lo importa."""

    nombre: str

    def reconocer(self, imagen_png: bytes, *, solo_digitos: bool = False) -> tuple[str, float]:
        """Devuelve (texto, confianza 0..1) del recorte de imagen."""
        ...
