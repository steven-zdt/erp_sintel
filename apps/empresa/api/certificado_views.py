"""API del Certificado de Existencia y Representacion Legal (Camara de Comercio).

Montada en /api/v1/empresas/certificados-existencia/ (config via apps/empresa/api/urls.py):

  POST   /                    sube el PDF (multipart `archivo`): lo guarda, lo lee y lo asocia a la empresa (ADMIN)
  GET    /                    certificados guardados, el mas reciente primero (ADMIN/OPERADOR)
  GET    /<uuid>/             detalle con la lectura completa
  GET    /<uuid>/descargar/   el PDF guardado (storage privado, solo por aqui)
  GET    /<uuid>/cambios/     vista previa: que cambiaria en la empresa y que cambio frente al certificado anterior
  POST   /<uuid>/aplicar/     copia grupo NIIF, matricula, RIT y representante legal a la empresa (ADMIN)
  GET    /alineacion/         cruce certificado <-> RUT <-> contabilidad (responsabilidades fiscales)

Los certificados no se editan ni se borran: son el rastro de soporte.
"""

from __future__ import annotations

from django.http import FileResponse
from django.utils import timezone
from drf_spectacular.utils import OpenApiTypes, extend_schema
from rest_framework import serializers, status
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from apps.core.api.base import BaseModelViewSet
from apps.core.api.mixins import ServiceErrorMixin
from apps.core.api.permissions import IsAdminRole, IsOperadorOrAdmin
from apps.empresa.models import CertificadoExistencia
from apps.empresa.services.certificado_service import CertificadoExistenciaService
from services.camara_comercio import CertificadoError

MAX_BYTES = 10 * 1024 * 1024


class CertificadoExistenciaSerializer(serializers.ModelSerializer):
    dias = serializers.SerializerMethodField(help_text="Dias desde la expedicion")
    vigente = serializers.SerializerMethodField(help_text="Es el certificado mas reciente")
    subido_por = serializers.SerializerMethodField()
    descarga = serializers.SerializerMethodField()

    class Meta:
        model = CertificadoExistencia
        fields = (
            "uuid",
            "fecha_expedicion",
            "codigo_verificacion",
            "camara",
            "grupo_niif",
            "representante_legal_nombre",
            "representante_legal_documento",
            "nombre_original",
            "tamano",
            "sha256",
            "advertencias",
            "aplicado_en",
            "created_at",
            "dias",
            "vigente",
            "subido_por",
            "descarga",
        )
        read_only_fields = fields

    def get_dias(self, obj) -> int:
        return (timezone.localdate() - obj.fecha_expedicion).days

    def get_vigente(self, obj) -> bool:
        vigente = CertificadoExistenciaService.vigente()
        return bool(vigente and vigente.pk == obj.pk)

    def get_subido_por(self, obj) -> str | None:
        return obj.subido_por.email if obj.subido_por_id else None

    def get_descarga(self, obj) -> str:
        return f"/api/v1/empresas/certificados-existencia/{obj.uuid}/descargar/"


class CertificadoExistenciaDetalleSerializer(CertificadoExistenciaSerializer):
    class Meta(CertificadoExistenciaSerializer.Meta):
        fields = (*CertificadoExistenciaSerializer.Meta.fields, "datos")
        read_only_fields = fields


class CertificadoSubidaSerializer(serializers.Serializer):
    archivo = serializers.FileField(
        help_text="PDF del certificado de existencia y representacion legal"
    )
    aplicar = serializers.BooleanField(
        required=False, default=False, help_text="Aplicar de una vez los datos a la empresa"
    )


class CertificadoExistenciaViewSet(ServiceErrorMixin, BaseModelViewSet):
    queryset = CertificadoExistencia.objects.select_related("subido_por").all()
    serializer_class = CertificadoExistenciaSerializer
    http_method_names = ["get", "post", "head", "options"]
    parser_classes = [MultiPartParser]

    _SOLO_ADMIN = ("create", "aplicar")

    def get_permissions(self):
        return [IsAdminRole()] if self.action in self._SOLO_ADMIN else [IsOperadorOrAdmin()]

    def get_serializer_class(self):
        if self.action == "retrieve":
            return CertificadoExistenciaDetalleSerializer
        if self.action == "create":
            return CertificadoSubidaSerializer
        return CertificadoExistenciaSerializer

    @extend_schema(
        request=CertificadoSubidaSerializer,
        responses={
            201: CertificadoExistenciaDetalleSerializer,
            200: CertificadoExistenciaDetalleSerializer,
            400: dict,
            422: dict,
        },
    )
    def create(self, request, *args, **kwargs):
        entrada = CertificadoSubidaSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        archivo = entrada.validated_data["archivo"]
        if archivo.size > MAX_BYTES:
            return Response(
                {"codigo": "archivo_muy_grande", "mensaje": "El PDF supera los 10 MB."},
                status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            )
        try:
            certificado, creado = CertificadoExistenciaService.registrar(
                archivo.read(), getattr(archivo, "name", ""), request.user
            )
        except CertificadoError as exc:
            return Response({"codigo": exc.codigo, "mensaje": str(exc)}, status=exc.http_status)
        except DRFValidationError as exc:  # NIT de otra empresa, empresa sin configurar...
            return self.handle_service_error(exc)
        cambios = (
            CertificadoExistenciaService.aplicar(certificado)
            if entrada.validated_data["aplicar"]
            else None
        )
        cuerpo = {
            **CertificadoExistenciaDetalleSerializer(
                certificado, context=self.get_serializer_context()
            ).data,
            "creado": creado,
            "cambios": cambios,
            "cambios_propuestos": CertificadoExistenciaService.cambios_propuestos(certificado),
            "cambios_vs_anterior": CertificadoExistenciaService.cambios_vs_anterior(certificado),
            "alineacion": CertificadoExistenciaService.alineacion(),
        }
        return Response(cuerpo, status=status.HTTP_201_CREATED if creado else status.HTTP_200_OK)

    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY, 404: dict})
    @action(detail=True, methods=["get"], url_path="descargar")
    def descargar(self, request, uuid=None):
        certificado = self.get_object()
        if not certificado.archivo.storage.exists(certificado.archivo.name):
            return Response(
                {"codigo": "archivo_no_encontrado", "mensaje": "El PDF ya no está en el servidor."},
                status=status.HTTP_404_NOT_FOUND,
            )
        return FileResponse(
            certificado.archivo.open("rb"),
            as_attachment=True,
            filename=certificado.nombre_original
            or f"certificado-existencia-{certificado.fecha_expedicion}.pdf",
            content_type="application/pdf",
        )

    @extend_schema(responses={200: dict})
    @action(detail=True, methods=["get"], url_path="cambios")
    def cambios(self, request, uuid=None):
        """Vista previa, sin guardar: lo que cambiaria en la empresa si se aplica este certificado
        (`propuestos`) y lo que cambio frente al certificado anterior (`vs_anterior`)."""
        certificado = self.get_object()
        return Response(
            {
                "propuestos": CertificadoExistenciaService.cambios_propuestos(certificado),
                "vs_anterior": CertificadoExistenciaService.cambios_vs_anterior(certificado),
            }
        )

    @extend_schema(request=None, responses={200: dict})
    @action(detail=True, methods=["post"], url_path="aplicar")
    def aplicar(self, request, uuid=None):
        """Copia los datos certificados a la empresa y devuelve los cambios hechos."""
        certificado = self.get_object()
        cambios = CertificadoExistenciaService.aplicar(certificado)
        return Response(
            {"cambios": cambios, "alineacion": CertificadoExistenciaService.alineacion()}
        )

    @extend_schema(responses={200: dict})
    @action(detail=False, methods=["get"], url_path="alineacion")
    def alineacion(self, request):
        """Cruce certificado <-> RUT <-> contabilidad: responsabilidades fiscales y su soporte contable."""
        return Response(CertificadoExistenciaService.alineacion())
