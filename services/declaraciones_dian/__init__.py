"""Lector de declaraciones/recibos de la DIAN descargados del portal (sin modelos). Hoy: formulario 2593 (Simple)."""

from .contracts import (
    DeclaracionError,
    FormularioNoSoportadoError,
    PdfInvalidoError,
    PdfSinTextoError,
)
from .f2593 import leer_f2593

__all__ = [
    "DeclaracionError",
    "FormularioNoSoportadoError",
    "PdfInvalidoError",
    "PdfSinTextoError",
    "leer_f2593",
]
