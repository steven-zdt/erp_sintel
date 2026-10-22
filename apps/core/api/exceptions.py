"""
Handler de excepciones DRF con formato de error consistente.

Siempre devuelve un dict con `detail_code` para que el frontend pueda
distinguir el tipo de error.

Referencia: https://www.django-rest-framework.org/api-guide/exceptions/
"""

import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import DataError, IntegrityError
from django.db.models.deletion import ProtectedError, RestrictedError
from rest_framework import status
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.views import exception_handler as drf_exception_handler

logger = logging.getLogger(__name__)


def _vista(context) -> str:
    vista = (context or {}).get("view")
    return type(vista).__name__ if vista is not None else "?"


class RegistroEnUso(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_code = "registro_en_uso"
    default_detail = "No se puede eliminar: el registro esta referenciado por otros documentos."


def _registro_en_uso(exc) -> RegistroEnUso:
    """ProtectedError/RestrictedError (FK PROTECT/RESTRICT) al borrar: es un
    conflicto con datos existentes (409), no un error del servidor (500)."""
    objetos = (
        getattr(exc, "protected_objects", None) or getattr(exc, "restricted_objects", None) or ()
    )
    modelos = sorted({obj._meta.verbose_name for obj in objetos})
    detalle = RegistroEnUso.default_detail
    if modelos:
        detalle = (
            f"No se puede eliminar: esta referenciado por {', '.join(str(m) for m in modelos)}."
        )
    return RegistroEnUso(detalle)


class DatoInvalido(APIException):
    status_code = status.HTTP_400_BAD_REQUEST
    default_code = "dato_invalido"
    default_detail = "Algun valor numerico o de texto excede el tamano o el rango permitido."


class ConflictoDeIntegridad(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_code = "conflicto_integridad"
    default_detail = "El registro entra en conflicto con datos existentes (duplicado o referencia)."


def exception_handler(exc, context):
    # full_clean() en modelos/servicios lanza el ValidationError de Django:
    # es un error de entrada (400), no un 500.
    if isinstance(exc, DjangoValidationError):
        detail = exc.message_dict if hasattr(exc, "error_dict") else exc.messages
        exc = ValidationError(detail)
    elif isinstance(exc, ProtectedError | RestrictedError):
        exc = _registro_en_uso(exc)
    elif isinstance(exc, DataError):
        # numeric field overflow, varchar demasiado largo: dato del cliente, no del servidor
        logger.warning("DataError en %s: %s", _vista(context), exc)
        exc = DatoInvalido()
    elif isinstance(exc, IntegrityError):
        logger.warning("IntegrityError en %s: %s", _vista(context), exc)
        exc = ConflictoDeIntegridad()

    response = drf_exception_handler(exc, context)
    if response is None:
        return None

    detail_code = getattr(exc, "default_code", "error")
    data = response.data

    if isinstance(data, dict):
        data["detail_code"] = detail_code
    elif isinstance(data, list):
        response.data = {
            "detail": data[0] if data else "Error de validacion",
            "detail_code": detail_code,
            "errors": data,
        }
    else:
        response.data = {
            "detail": str(data) if data else "Error desconocido",
            "detail_code": detail_code,
        }

    return response
