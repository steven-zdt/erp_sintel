"""
Mixins base del Service Layer para ViewSets.

En crm_sintel SintelDSVMixin resolvia `empresa_id` desde el perfil del
usuario y BaseServiceMixin lo pasaba a cada selector. En single-tenant los
selectores ya no reciben empresa; solo se conserva el acceso a servicios y
el mapeo uniforme de errores.
"""

import logging

from django.core.exceptions import ObjectDoesNotExist
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import DataError, IntegrityError
from django.http import Http404
from rest_framework import status
from rest_framework.exceptions import PermissionDenied as DRFPermissionDenied
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.response import Response

from apps.core.api.exceptions import ConflictoDeIntegridad, DatoInvalido

logger = logging.getLogger(__name__)


class ServiceErrorMixin:
    """Mapeo estandarizado de excepciones de servicios a respuestas DRF."""

    def handle_service_error(self, exc: Exception) -> Response:
        if isinstance(exc, DRFValidationError):
            return Response(exc.detail, status=status.HTTP_422_UNPROCESSABLE_ENTITY)

        if isinstance(exc, DjangoValidationError):
            # Ej. un uuid mal formado en la URL (`filter(uuid="None")`): es un
            # error del cliente, no un 500.
            return Response(
                {"error": "invalid", "message": exc.messages},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if isinstance(exc, ObjectDoesNotExist | Http404):
            return Response(
                {"error": "not_found", "message": "El recurso solicitado no existe."},
                status=status.HTTP_404_NOT_FOUND,
            )

        if isinstance(exc, DRFPermissionDenied):
            return Response(
                {"error": "forbidden", "message": exc.detail},
                status=status.HTTP_403_FORBIDDEN,
            )

        if isinstance(exc, ValueError):
            # Los servicios lanzan ValueError con un mensaje pensado para el usuario
            # ("ya esta anulado", "cantidad invalida"): es un error de entrada, no un 500.
            return Response(
                {"error": "invalid", "message": str(exc)}, status=status.HTTP_400_BAD_REQUEST
            )

        if isinstance(exc, DataError):
            return Response(
                {"error": "dato_invalido", "message": DatoInvalido.default_detail},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if isinstance(exc, IntegrityError):
            return Response(
                {"error": "conflicto_integridad", "message": ConflictoDeIntegridad.default_detail},
                status=status.HTTP_409_CONFLICT,
            )

        # El detalle (str/tipo de la excepcion) va al log, no al cliente.
        logger.error("[ServiceError] %s: %s", type(exc).__name__, exc, exc_info=True)
        return Response(
            {"error": "internal_service_error", "message": "Error interno del servidor."},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


class SintelServiceMixin:
    """Inyecta una instancia perezosa de `service_class` en el ViewSet."""

    service_class = None
    _service_inst = None

    @property
    def service(self):
        if self._service_inst is None:
            if self.service_class is None:
                raise AttributeError(f"{self.__class__.__name__} debe definir service_class.")
            self._service_inst = self.service_class()
        return self._service_inst


class BaseServiceMixin:
    """
    Acceso estandar a Selector, CRUDService y BusinessService.

    Uso:
        class GastoViewSet(BaseServiceMixin, ServiceErrorMixin, BaseModelViewSet):
            selector_class = GastoSelector
            crud_service_class = GastoCRUDService
            business_service_class = GastoBusinessService

    El selector expone `get_list(search=None)` y `get_detail(lookup_value)`.
    """

    selector_class = None
    crud_service_class = None
    business_service_class = None

    def get_qs_list(self):
        if self.selector_class is None:
            raise NotImplementedError(f"{self.__class__.__name__} debe definir selector_class")
        search = self.request.query_params.get("search") if hasattr(self, "request") else None
        return self.selector_class.get_list(search=search)

    def get_qs_detail(self):
        if self.selector_class is None:
            raise NotImplementedError(f"{self.__class__.__name__} debe definir selector_class")
        lookup_url_kwarg = self.lookup_url_kwarg or self.lookup_field or "pk"
        return self.selector_class.get_detail(self.kwargs.get(lookup_url_kwarg))

    def _get_sede(self):
        """Sede activa del request (ver apps.core.services.sede_context)."""
        from apps.core.services.sede_context import resolve_sede_activa

        return resolve_sede_activa(getattr(self, "request", None))

    def _perfil_actual(self):
        """Perfil del usuario del request, creandolo si falta: el Perfil es perezoso y
        un cliente solo-API (JWT/Swagger) puede no tenerlo aun."""
        from apps.perfil.services.crud_service import PerfilCRUDService

        return PerfilCRUDService.perfil_de(getattr(getattr(self, "request", None), "user", None))


class FechaEnEjercicioMixin:
    """Valida, al crear, que la fecha del documento pertenezca al periodo de trabajo.

    Se engancha en `initial()` (antes del handler) para no depender de que el ViewSet redefina
    `create`. `campo_fecha_ejercicio` nombra el campo de fecha del payload; sin valor, hoy.
    """

    campo_fecha_ejercicio = "fecha"

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if getattr(self, "action", None) != "create":
            return
        from django.core.exceptions import ValidationError as DjangoValidationError
        from django.utils.dateparse import parse_date, parse_datetime
        from rest_framework.exceptions import ValidationError as DRFValidationError

        from apps.core.ejercicios import validar_fecha_en_ejercicio

        bruto = (
            request.data.get(self.campo_fecha_ejercicio) if hasattr(request.data, "get") else None
        )
        fecha = None
        if bruto:
            texto = str(bruto)
            try:
                momento = parse_datetime(texto)
                fecha = momento.date() if momento else parse_date(texto[:10])
            except ValueError:
                fecha = None  # fecha mal formada: la rechaza el serializer con su propio mensaje
        try:
            validar_fecha_en_ejercicio(fecha, campo=self.campo_fecha_ejercicio)
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.message_dict) from exc
