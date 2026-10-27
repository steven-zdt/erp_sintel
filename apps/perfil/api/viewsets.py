"""
ViewSets de la app perfil (/api/v1/perfil/...).

- GET    perfiles/                          -> list (autenticado)
- POST   perfiles/                          -> crear colaborador (ADMIN)
- GET    perfiles/<uuid>/                   -> detalle (autenticado)
- PATCH  perfiles/<uuid>/                   -> editar (ADMIN)
- DELETE perfiles/<uuid>/                   -> eliminar (ADMIN)
- GET/PATCH perfiles/me/                    -> perfil propio
- PATCH  perfiles/<uuid>/assign-rol/        -> asignar rol (ADMIN)
- PATCH  perfiles/<uuid>/set-active/        -> activar/desactivar usuario (ADMIN)
- GET    perfiles/render-offcanvas/crear/   -> HTML (HTMX)
- GET    perfiles/<uuid>/render-offcanvas/{editar,detalle}/
"""

import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from django.http import HttpResponse
from django.template.loader import render_to_string
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from apps.core.api.base import BaseModelViewSet
from apps.core.api.permissions import IsAdminOrReadOnly, get_rol
from apps.perfil.models import Departamento, Perfil
from apps.perfil.services.business_service import PerfilBusinessService
from apps.perfil.services.selectors import DepartamentoSelector, PerfilSelector
from apps.usuarios.models import Rol

from .serializers import (
    DepartamentoSerializer,
    PerfilActivoSerializer,
    PerfilRolSerializer,
    PerfilSerializer,
)

logger = logging.getLogger(__name__)


def _mensaje(exc: Exception) -> str:
    if isinstance(exc, DjangoValidationError) and getattr(exc, "messages", None):
        return exc.messages[0]
    return str(exc)


class PerfilViewSet(BaseModelViewSet):
    """Router: delega la logica en PerfilBusinessService."""

    serializer_class = PerfilSerializer
    queryset = Perfil.objects.none()
    http_method_names = ["get", "post", "put", "patch", "delete", "head", "options"]

    @property
    def perfil_service(self) -> PerfilBusinessService:
        return PerfilBusinessService()

    def _require_admin(self, accion: str):
        if get_rol(self.request.user) != Rol.ADMIN:
            raise PermissionDenied(f"Se requiere rol ADMIN para {accion}.")

    def get_queryset(self):
        return PerfilSelector.get_list(search=self.request.query_params.get("search"))

    def create(self, request, *args, **kwargs):
        self._require_admin("crear perfiles")
        data = request.data.dict() if hasattr(request.data, "dict") else dict(request.data)
        try:
            profile = self.perfil_service.create_profile_for_user(data)
        except DjangoValidationError as e:
            return Response(
                {"error": "error_creacion", "message": _mensaje(e)},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(self.get_serializer(profile).data, status=status.HTTP_201_CREATED)

    def retrieve(self, request, *args, **kwargs):
        try:
            profile = self.perfil_service.get_profile(kwargs["uuid"])
        except Perfil.DoesNotExist as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        return Response(self.get_serializer(profile).data)

    def update(self, request, *args, **kwargs):
        self._require_admin("editar perfiles")
        partial = kwargs.pop("partial", False)
        try:
            profile = self.perfil_service.get_profile(kwargs["uuid"])
        except Perfil.DoesNotExist as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        serializer = self.get_serializer(profile, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        updated = self.perfil_service.update_profile_by_uuid(
            kwargs["uuid"], serializer.validated_data
        )
        return Response(self.get_serializer(updated).data)

    def destroy(self, request, *args, **kwargs):
        self._require_admin("eliminar perfiles")
        try:
            target = self.perfil_service.get_profile(kwargs["uuid"])
        except Perfil.DoesNotExist as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

        if target.user_id == request.user.id:
            return Response(
                {"error": "No puedes eliminar tu propio perfil de usuario."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if self.perfil_service.is_primary_admin(target.user):
            return Response(
                {"error": "No se puede eliminar al administrador principal."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            self.perfil_service.delete_profile(kwargs["uuid"], actor=request.user)
        except DjangoValidationError as e:
            return Response({"error": _mensaje(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=False, methods=["get", "patch"], url_path="me")
    def me(self, request):
        if request.method == "GET":
            profile = self.perfil_service.get_or_initialize_profile(request.user)
            return Response(self.get_serializer(profile).data)

        serializer = self.get_serializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        try:
            updated = self.perfil_service.update_user_profile(
                request.user, serializer.validated_data
            )
        except DjangoValidationError as e:
            return Response({"error": _mensaje(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(updated).data)

    @action(detail=True, methods=["patch"], url_path="assign-rol", url_name="assign-rol")
    def assign_rol(self, request, uuid=None):
        self._require_admin("asignar roles")
        rol_serializer = PerfilRolSerializer(data=request.data)
        rol_serializer.is_valid(raise_exception=True)
        try:
            updated = self.perfil_service.assign_rol(
                uuid, rol_serializer.validated_data["rol"], actor=request.user
            )
        except Perfil.DoesNotExist as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        except DjangoValidationError as e:
            return Response({"error": _mensaje(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(updated).data)

    @extend_schema(request=PerfilActivoSerializer)
    @action(detail=True, methods=["patch"], url_path="set-active", url_name="set-active")
    def set_active(self, request, uuid=None):
        """Activa o desactiva el acceso del usuario (ADMIN). Un ADMIN no se desactiva a si mismo."""
        self._require_admin("activar o desactivar usuarios")
        serializer = PerfilActivoSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            updated = self.perfil_service.set_active(
                uuid, serializer.validated_data["activo"], actor=request.user
            )
        except Perfil.DoesNotExist as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        except DjangoValidationError as e:
            return Response({"error": _mensaje(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(updated).data)

    def _html(self, template, context) -> HttpResponse:
        return HttpResponse(
            render_to_string(template, context, request=self.request), content_type="text/html"
        )

    @action(detail=False, methods=["get"], url_path="render-offcanvas/crear")
    def render_offcanvas_crear(self, request):
        return self._html(
            "perfil/offcanvas_crear_perfil.html",
            {
                "rol_choices": Rol.choices,
                "departamentos": DepartamentoSelector.get_list().filter(activo=True),
            },
        )

    @action(detail=True, methods=["get"], url_path="render-offcanvas/editar")
    def render_offcanvas_editar(self, request, uuid=None):
        try:
            profile = self.perfil_service.get_profile(uuid)
        except Perfil.DoesNotExist as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        return self._html(
            "perfil/offcanvas_editar_perfil.html",
            {
                "profile": profile,
                "is_admin": get_rol(request.user) == Rol.ADMIN,
                "rol_choices": Rol.choices,
                "departamentos": DepartamentoSelector.get_list().filter(activo=True),
            },
        )

    @action(detail=True, methods=["get"], url_path="render-offcanvas/detalle")
    def render_offcanvas_detalle(self, request, uuid=None):
        try:
            profile = self.perfil_service.get_profile(uuid)
        except Perfil.DoesNotExist as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        return self._html("perfil/offcanvas_detalle_perfil.html", {"profile": profile})


class DepartamentoViewSet(BaseModelViewSet):
    permission_classes = [IsAdminOrReadOnly]
    serializer_class = DepartamentoSerializer
    queryset = Departamento.objects.none()

    def get_queryset(self):
        return DepartamentoSelector.get_list(search=self.request.query_params.get("search"))

    @staticmethod
    def _as_drf_error(exc: DjangoValidationError):
        detail = exc.message_dict if hasattr(exc, "message_dict") else exc.messages
        return serializers.ValidationError(detail)

    def perform_create(self, serializer):
        try:
            serializer.instance = PerfilBusinessService.create_departamento(
                serializer.validated_data
            )
        except DjangoValidationError as e:
            raise self._as_drf_error(e) from e

    def perform_update(self, serializer):
        try:
            serializer.instance = PerfilBusinessService.update_departamento(
                serializer.instance, serializer.validated_data
            )
        except DjangoValidationError as e:
            raise self._as_drf_error(e) from e

    def perform_destroy(self, instance):
        PerfilBusinessService.delete_departamento(instance)
