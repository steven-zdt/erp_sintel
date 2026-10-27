"""Errores del lector de declaraciones de la DIAN: codigo estable y status HTTP con que la API los expone."""

from __future__ import annotations


class DeclaracionError(Exception):
    codigo = "declaracion_error"
    http_status = 422


class PdfInvalidoError(DeclaracionError):
    codigo = "pdf_invalido"
    http_status = 400


class PdfSinTextoError(DeclaracionError):
    codigo = "pdf_sin_texto"


class FormularioNoSoportadoError(DeclaracionError):
    codigo = "formulario_no_soportado"
