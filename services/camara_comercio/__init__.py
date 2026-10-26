"""Lector del Certificado de Existencia y Representacion Legal de la Camara de Comercio (sin modelos)."""

from .contracts import CertificadoError, NoEsCertificadoError, PdfInvalidoError, PdfSinTextoError
from .parser import leer_certificado

__all__ = [
    "CertificadoError",
    "NoEsCertificadoError",
    "PdfInvalidoError",
    "PdfSinTextoError",
    "leer_certificado",
]
