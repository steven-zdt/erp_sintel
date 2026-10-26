"""Errores del lector del certificado de existencia y representacion legal (Camara de Comercio)."""

from __future__ import annotations


class CertificadoError(Exception):
    """Base: lleva un codigo estable y el status HTTP con que la API lo expone."""

    codigo = "certificado_error"
    http_status = 422


class PdfInvalidoError(CertificadoError):
    codigo = "pdf_invalido"
    http_status = 400


class PdfSinTextoError(CertificadoError):
    codigo = "pdf_sin_texto"


class NoEsCertificadoError(CertificadoError):
    codigo = "no_es_certificado"
