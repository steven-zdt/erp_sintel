"""API de los soportes pendientes de ajustes contables (lista, carga y descarga autenticada)."""

from django.core.exceptions import ValidationError as DjangoValidationError
from django.http import FileResponse
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import serializers, status
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response

from apps.contabilidad.models import SoporteContable, SoporteContableArchivo
from apps.contabilidad.services.soportes_service import SoportesContablesService
from apps.core.api.base import BaseModelViewSet
from apps.core.api.mixins import ServiceErrorMixin
from apps.core.api.permissions import IsOperadorOrAdminOrReadOnly
from apps.perfil.services.crud_service import PerfilCRUDService


class SoporteArchivoSerializer(serializers.ModelSerializer):
    class Meta:
        model = SoporteContableArchivo
        fields = ["uuid", "nombre", "observaciones", "created_at"]
        read_only_fields = fields


class SoporteContableSerializer(serializers.ModelSerializer):
    estado = serializers.CharField(read_only=True)
    archivos = SoporteArchivoSerializer(many=True, read_only=True)

    class Meta:
        model = SoporteContable
        fields = ["uuid", "codigo", "titulo", "ajuste", "valor", "requerido", "estado", "archivos"]
        read_only_fields = fields


class SoporteContableViewSet(ServiceErrorMixin, BaseModelViewSet):
    """
    GET  /api/v1/contabilidad/soportes-contables/                       -- lista con estado PENDIENTE/CARGADO
    POST /api/v1/contabilidad/soportes-contables/{uuid}/archivos/       -- sube un archivo (multipart: archivo)
    GET  /api/v1/contabilidad/soportes-contables/{uuid}/archivos/{archivo_uuid}/descargar/
    VISOR solo lee; ADMIN y OPERADOR suben. El archivo vive en storage privado.
    """

    permission_classes = [IsOperadorOrAdminOrReadOnly]
    serializer_class = SoporteContableSerializer
    http_method_names = ["get", "post", "head", "options"]
    pagination_class = None

    def get_queryset(self):
        return SoportesContablesService.listar()

    @extend_schema(exclude=True)  # los soportes se siembran; solo se les suben archivos
    def create(self, request, *args, **kwargs):
        return Response(status=status.HTTP_405_METHOD_NOT_ALLOWED)

    @extend_schema(
        request=inline_serializer(
            "SoporteArchivoUpload",
            {
                "archivo": serializers.FileField(),
                "observaciones": serializers.CharField(required=False),
            },
        ),
        responses={201: SoporteArchivoSerializer},
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="archivos",
        parser_classes=[MultiPartParser, FormParser],
    )
    def archivos(self, request, uuid=None):
        soporte = self.get_object()
        archivo = request.FILES.get("archivo")
        if archivo is None:
            raise DRFValidationError({"archivo": "Adjunte el archivo."})
        try:
            creado = SoportesContablesService.subir(
                soporte,
                archivo,
                PerfilCRUDService.perfil_de(request.user),
                request.data.get("observaciones", ""),
            )
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.message_dict) from exc
        return Response(SoporteArchivoSerializer(creado).data, status=status.HTTP_201_CREATED)

    @extend_schema(responses={(200, "application/octet-stream"): bytes})
    @action(
        detail=True,
        methods=["get"],
        url_path=r"archivos/(?P<archivo_uuid>[0-9a-f-]{36})/descargar",
    )
    def descargar(self, request, uuid=None, archivo_uuid=None):
        soporte = self.get_object()
        try:
            doc = SoportesContablesService.archivo_de(soporte, archivo_uuid)
        except SoporteContableArchivo.DoesNotExist as exc:
            raise NotFound("Archivo no encontrado para este soporte.") from exc
        return FileResponse(doc.archivo.open("rb"), as_attachment=True, filename=doc.nombre)
