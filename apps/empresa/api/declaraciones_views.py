"""API de las declaraciones presentadas ante la DIAN (hoy el F-2593 del Regimen Simple).

Montada en /api/v1/empresas/declaraciones-dian/ (config via apps/empresa/api/urls.py):

  POST   /                    sube el PDF descargado del portal (multipart `archivo`): lo guarda y lo lee (ADMIN)
  GET    /                    declaraciones guardadas, filtro `?anio=` y `?formulario=` (ADMIN/OPERADOR)
  GET    /<uuid>/             detalle con las casillas leidas
  GET    /<uuid>/descargar/   el PDF guardado (storage privado, solo por aqui)
  GET    /<uuid>/contraste/   lo declarado frente a lo que el ERP calcula con sus facturas del bimestre
  GET    /resumen/?anio=      los seis bimestres del ano: presentado o pendiente

Las declaraciones no se editan ni se borran: son el rastro de lo presentado.
"""

from __future__ import annotations

from datetime import date

from django.http import FileResponse
from drf_spectacular.utils import OpenApiParameter, OpenApiTypes, extend_schema
from rest_framework import serializers, status
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from apps.core.api.base import BaseModelViewSet
from apps.core.api.mixins import ServiceErrorMixin
from apps.core.api.permissions import IsAdminRole, IsOperadorOrAdmin
from apps.empresa.models import DeclaracionDian
from apps.empresa.services.declaracion_service import DeclaracionDianService
from apps.empresa.services.liquidacion_dian import como_json
from services.declaraciones_dian import DeclaracionError

MAX_BYTES = 10 * 1024 * 1024


class DeclaracionDianSerializer(serializers.ModelSerializer):
    subido_por = serializers.SerializerMethodField()
    descarga = serializers.SerializerMethodField()
    vigente = serializers.SerializerMethodField(help_text="Es la que rige el periodo")

    class Meta:
        model = DeclaracionDian
        fields = (
            "uuid",
            "formulario",
            "anio",
            "periodo",
            "numero_formulario",
            "recibo_490",
            "fecha_pago",
            "tarifa",
            "ingresos_brutos",
            "anticipo_simple",
            "iva_generado",
            "iva_descontable",
            "advertencias",
            "nombre_original",
            "tamano",
            "sha256",
            "created_at",
            "vigente",
            "subido_por",
            "descarga",
        )
        read_only_fields = fields

    def get_subido_por(self, obj) -> str | None:
        return obj.subido_por.email if obj.subido_por_id else None

    def get_descarga(self, obj) -> str:
        return f"/api/v1/empresas/declaraciones-dian/{obj.uuid}/descargar/"

    def get_vigente(self, obj) -> bool:
        vigente = DeclaracionDianService.vigente(obj.anio, obj.periodo, obj.formulario)
        return bool(vigente and vigente.pk == obj.pk)


class DeclaracionDianDetalleSerializer(DeclaracionDianSerializer):
    class Meta(DeclaracionDianSerializer.Meta):
        fields = (*DeclaracionDianSerializer.Meta.fields, "valores", "detalle")
        read_only_fields = fields


class DeclaracionSubidaSerializer(serializers.Serializer):
    archivo = serializers.FileField(
        help_text="PDF del formulario 2593 descargado del portal MUISCA"
    )


class DeclaracionDianViewSet(ServiceErrorMixin, BaseModelViewSet):
    queryset = DeclaracionDian.objects.select_related("subido_por").all()
    serializer_class = DeclaracionDianSerializer
    http_method_names = ["get", "post", "head", "options"]
    parser_classes = [MultiPartParser]

    def get_permissions(self):
        return [IsAdminRole()] if self.action == "create" else [IsOperadorOrAdmin()]

    def get_serializer_class(self):
        if self.action == "retrieve":
            return DeclaracionDianDetalleSerializer
        if self.action == "create":
            return DeclaracionSubidaSerializer
        return DeclaracionDianSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        if self.action == "list":
            anio = self.request.query_params.get("anio")
            if anio and anio.isdigit():
                qs = qs.filter(anio=int(anio))
            formulario = self.request.query_params.get("formulario")
            if formulario:
                qs = qs.filter(formulario=formulario)
        return qs

    @extend_schema(
        request=DeclaracionSubidaSerializer,
        responses={
            201: DeclaracionDianDetalleSerializer,
            200: DeclaracionDianDetalleSerializer,
            400: dict,
            422: dict,
        },
    )
    def create(self, request, *args, **kwargs):
        entrada = DeclaracionSubidaSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        archivo = entrada.validated_data["archivo"]
        if archivo.size > MAX_BYTES:
            return Response(
                {"codigo": "archivo_muy_grande", "mensaje": "El PDF supera los 10 MB."},
                status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            )
        try:
            declaracion, creada = DeclaracionDianService.registrar(
                archivo.read(), getattr(archivo, "name", ""), request.user
            )
        except DeclaracionError as exc:
            return Response({"codigo": exc.codigo, "mensaje": str(exc)}, status=exc.http_status)
        except DRFValidationError as exc:  # NIT de otra empresa, empresa sin configurar...
            return self.handle_service_error(exc)
        cuerpo = {
            **DeclaracionDianDetalleSerializer(
                declaracion, context=self.get_serializer_context()
            ).data,
            "creada": creada,
        }
        return Response(cuerpo, status=status.HTTP_201_CREATED if creada else status.HTTP_200_OK)

    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY, 404: dict})
    @action(detail=True, methods=["get"], url_path="descargar")
    def descargar(self, request, uuid=None):
        declaracion = self.get_object()
        if not declaracion.archivo.storage.exists(declaracion.archivo.name):
            return Response(
                {"codigo": "archivo_no_encontrado", "mensaje": "El PDF ya no esta en el servidor."},
                status=status.HTTP_404_NOT_FOUND,
            )
        return FileResponse(
            declaracion.archivo.open("rb"),
            as_attachment=True,
            filename=declaracion.nombre_original or f"{declaracion.numero_formulario}.pdf",
            content_type="application/pdf",
        )

    @extend_schema(responses={200: dict})
    @action(detail=True, methods=["get"], url_path="contraste")
    def contraste(self, request, uuid=None):
        """Lo declarado en el bimestre frente a lo que el ERP calcula con sus facturas aceptadas."""
        return Response(como_json(DeclaracionDianService.contraste(self.get_object())))

    @extend_schema(
        parameters=[
            OpenApiParameter("anio", int, description="Ano gravable (por defecto el actual).")
        ],
        responses={200: dict},
    )
    @action(detail=False, methods=["get"], url_path="resumen")
    def resumen(self, request):
        """Los seis bimestres del ano: cual declaracion rige cada uno o pendiente de cargar."""
        anio = request.query_params.get("anio") or str(date.today().year)
        if not (anio.isdigit() and 2000 <= int(anio) <= 2100):
            raise DRFValidationError({"anio": "Indica un ano entre 2000 y 2100."})
        return Response(como_json(DeclaracionDianService.resumen_anio(int(anio))))
