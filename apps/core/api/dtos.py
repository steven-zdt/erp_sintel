"""
DTOs del Service Layer: respuesta unificada de business services.

Uso:
    return ServiceResponse.created({"gasto": data})
    return ServiceResponse.validation_error(["invalid_amount"])
"""

from typing import Any, NamedTuple


class ServiceResponse(NamedTuple):
    success: bool
    data: dict[str, Any] | None = None
    status_code: int = 200
    errors: list[str] | None = None
    message: str | None = None

    @staticmethod
    def ok(data: dict[str, Any], status_code: int = 200) -> ServiceResponse:
        return ServiceResponse(success=True, data=data, status_code=status_code)

    @staticmethod
    def created(data: dict[str, Any]) -> ServiceResponse:
        return ServiceResponse(success=True, data=data, status_code=201)

    @staticmethod
    def error(
        errors: list[str], status_code: int = 422, message: str | None = None
    ) -> ServiceResponse:
        return ServiceResponse(
            success=False, errors=errors, status_code=status_code, message=message
        )

    @staticmethod
    def validation_error(errors: list[str], message: str | None = None) -> ServiceResponse:
        return ServiceResponse.error(errors, status_code=422, message=message)

    @staticmethod
    def not_found(message: str = "Recurso no encontrado") -> ServiceResponse:
        return ServiceResponse(success=False, errors=[message], status_code=404, message=message)

    @staticmethod
    def server_error(message: str = "Error interno del servidor") -> ServiceResponse:
        return ServiceResponse(success=False, errors=[message], status_code=500, message=message)


class CreateResponse(NamedTuple):
    """Legacy: preferir ServiceResponse.created()."""

    instance: Any
    message: str | None = None
    status_code: int = 201


class UpdateResponse(NamedTuple):
    """Legacy: preferir ServiceResponse.ok()."""

    instance: Any
    message: str | None = None
    status_code: int = 200


class DeleteResponse(NamedTuple):
    success: bool
    message: str | None = None
    status_code: int = 204
