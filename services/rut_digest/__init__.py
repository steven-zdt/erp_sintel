"""
RUT Digest: servicio reutilizable que convierte el PDF del RUT (DIAN) en un resultado normalizado.

Estado: fase 1 parcial (contrato, esquema, validadores, serializadores, mapeo y adaptador de OCR).
Falta el parser por zonas (rutas A y B), que depende del motor de OCR; ver PLAN_RUT_DIGEST.md.
"""

from .contracts import ESQUEMA_VERSION, EstadoDigest, ResultadoRut, RutDigestError
from .esquema import JSON_SCHEMA, validar
from .mapeo import (
    a_cliente,
    a_empresa,
    a_proveedor,
    contacto_representante,
    representante_proveedor,
    sugerencia_cliente,
    sugerencia_empresa,
    sugerencia_proveedor,
)
from .serializadores import serializar
from .validators import calcular_dv, dv_coincide

__all__ = [
    "ESQUEMA_VERSION",
    "JSON_SCHEMA",
    "EstadoDigest",
    "ResultadoRut",
    "RutDigestError",
    "a_cliente",
    "a_empresa",
    "a_proveedor",
    "representante_proveedor",
    "sugerencia_proveedor",
    "contacto_representante",
    "sugerencia_cliente",
    "sugerencia_empresa",
    "calcular_dv",
    "dv_coincide",
    "serializar",
    "validar",
]
