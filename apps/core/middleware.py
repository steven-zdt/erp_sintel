"""
SintelExceptionMiddleware: manejo centralizado de excepciones no capturadas.

- Loguea la excepcion con usuario, ruta y traceback.
- Para rutas /api/ responde JSON estandarizado (nunca envia el traceback).
- Para el resto delega al handler estandar de Django.
"""

import logging

from django.http import JsonResponse

logger = logging.getLogger(__name__)

_CODIGOS = {
    400: ("BAD_REQUEST", "Solicitud invalida"),
    401: ("UNAUTHORIZED", "No autorizado"),
    403: ("FORBIDDEN", "Acceso denegado"),
    404: ("NOT_FOUND", "Recurso no encontrado"),
    409: ("CONFLICT", "Conflicto en la solicitud"),
    422: ("VALIDATION_ERROR", "Error de validacion"),
}


class SintelExceptionMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_exception(self, request, exception):
        user = getattr(request, "user", None)
        user_info = f"{user.username} (id: {user.id})" if user and user.is_authenticated else "anon"
        logger.error(
            "[SintelExceptionMiddleware] Excepcion no manejada | usuario=%s | %s %s | %s: %s",
            user_info,
            request.method,
            request.path,
            type(exception).__name__,
            exception,
            exc_info=exception,
        )

        if not request.path.startswith("/api/"):
            return None

        status_code = getattr(exception, "status_code", None) or getattr(exception, "status", 500)
        if not isinstance(status_code, int):
            status_code = 500
        error_code, message = _CODIGOS.get(
            status_code, ("INTERNAL_SERVER_ERROR", "Error interno del servidor")
        )

        detail = getattr(exception, "detail", None)
        if isinstance(detail, str):
            message = detail
        elif isinstance(detail, dict):
            message = detail.get("message") or detail.get("detail") or message
        elif status_code != 500 and str(exception):
            message = str(exception)

        return JsonResponse(
            {"status": status_code, "message": message, "code": error_code},
            status=status_code,
        )
