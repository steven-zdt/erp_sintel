"""
API de las plantillas de gobernanza de cotizacion (reglas por tipo de cotizacion editables).

/api/v1/cotizaciones/plantillas/ : listar, crear, editar parametros, duplicar (version nueva), activar
(vigente por tipo de cotizacion) y eliminar. Lectura para todos los roles, escritura solo ADMIN.
"""

from django.db.models import Count
from drf_spectacular.utils import OpenApiParameter, extend_schema, inline_serializer
from rest_framework import serializers, status
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.core.api.base import BaseModelViewSet
from apps.core.api.mixins import ServiceErrorMixin
from apps.core.api.permissions import IsAdminOrReadOnly
from apps.cotizaciones.choices.ambito_plantilla import AMBITOS_PLANTILLA_COTIZACION
from apps.cotizaciones.models import PlantillaCotizacion
from apps.cotizaciones.services.plantilla_parametros import (
    ESQUEMA,
    ReglasCotizacion,
    parametros_defecto,
    validar_parametros,
)
from apps.cotizaciones.services.plantilla_service import PlantillaCotizacionService, resolver


class PlantillaCotizacionSerializer(serializers.ModelSerializer):
    uuid = serializers.UUIDField(read_only=True)
    ambito_display = serializers.CharField(source="get_ambito_display", read_only=True)
    cotizaciones_count = serializers.IntegerField(read_only=True, default=0)
    parametros = serializers.JSONField(required=False)

    class Meta:
        model = PlantillaCotizacion
        fields = [
            "uuid",
            "nombre",
            "version",
            "descripcion",
            "ambito",
            "ambito_display",
            "parametros",
            "activa",
            "vigente_desde",
            "cotizaciones_count",
            "created_at",
            "updated_at",
        ]
        # Sin validadores de unicidad automaticos: el servicio versiona (nombre + version).
        validators = []
        read_only_fields = ["version", "activa", "vigente_desde", "created_at", "updated_at"]

    def to_representation(self, instance):
        datos = super().to_representation(instance)
        datos["parametros"] = ReglasCotizacion(instance.parametros).datos
        return datos

    def validate_parametros(self, value):
        return validar_parametros(value)


class PlantillaCotizacionViewSet(ServiceErrorMixin, BaseModelViewSet):
    serializer_class = PlantillaCotizacionSerializer
    permission_classes = [IsAdminOrReadOnly]
    pagination_class = None  # son pocas plantillas: la pantalla las trae todas

    def get_queryset(self):
        return PlantillaCotizacion.objects.annotate(cotizaciones_count=Count("cotizaciones"))

    def _responder(self, plantilla, codigo=status.HTTP_200_OK):
        plantilla = self.get_queryset().get(pk=plantilla.pk)
        return Response(self.get_serializer(plantilla).data, status=codigo)

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        datos = serializer.validated_data
        plantilla = PlantillaCotizacionService.crear(
            nombre=datos.get("nombre"),
            descripcion=datos.get("descripcion", ""),
            ambito=datos.get("ambito", "GENERAL"),
            parametros=datos.get("parametros"),
        )
        return self._responder(plantilla, status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        kwargs["partial"] = True
        serializer = self.get_serializer(self.get_object(), data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        plantilla = PlantillaCotizacionService.actualizar(
            serializer.instance, dict(serializer.validated_data)
        )
        return self._responder(plantilla)

    def destroy(self, request, *args, **kwargs):
        PlantillaCotizacionService.eliminar(self.get_object())
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        request=inline_serializer(
            "DuplicarPlantillaCotizacion", {"nombre": serializers.CharField(required=False)}
        )
    )
    @action(detail=True, methods=["post"], url_path="duplicar")
    def duplicar(self, request, uuid=None):
        """Crea una version nueva (inactiva) con los mismos parametros."""
        plantilla = PlantillaCotizacionService.duplicar(
            self.get_object(), (request.data.get("nombre") or None)
        )
        return self._responder(plantilla, status.HTTP_201_CREATED)

    @extend_schema(request=None)
    @action(detail=True, methods=["post"], url_path="activar")
    def activar(self, request, uuid=None):
        """La deja vigente para su tipo de cotizacion; la anterior pasa a historica."""
        return self._responder(PlantillaCotizacionService.activar(self.get_object()))

    @extend_schema(
        parameters=[
            OpenApiParameter("tipo", str),
            OpenApiParameter("aiu", bool, description="true: la plantilla de la modalidad AIU"),
        ],
        responses=inline_serializer(
            "ReglasDeUnTipoDeCotizacion",
            {
                "plantilla": serializers.DictField(allow_null=True),
                "parametros": serializers.DictField(),
            },
        ),
    )
    @action(detail=False, methods=["get"], url_path="aplicable")
    def aplicable(self, request):
        """Reglas que aplican a un tipo de cotizacion (?tipo=): el formulario de crear las muestra
        antes de enviar."""
        aiu = str(request.query_params.get("aiu", "")).lower() in ("1", "true", "si")
        plantilla, reglas = resolver(request.query_params.get("tipo") or None, aplica_aiu=aiu)
        return Response(
            {
                "plantilla": (
                    {
                        "uuid": str(plantilla.uuid),
                        "nombre": plantilla.nombre,
                        "version": plantilla.version,
                    }
                    if plantilla
                    else None
                ),
                "parametros": reglas.datos,
            }
        )

    @extend_schema(
        responses=inline_serializer(
            "EsquemaPlantillaCotizacion",
            {
                "esquema": serializers.ListField(child=serializers.DictField()),
                "defecto": serializers.DictField(),
                "ambitos": serializers.ListField(
                    child=serializers.ListField(child=serializers.CharField())
                ),
            },
        ),
    )
    @action(detail=False, methods=["get"], url_path="esquema")
    def esquema(self, request):
        """Campos editables (etiquetas, unidades), valores por defecto y tipos de cotizacion."""
        return Response(
            {
                "esquema": ESQUEMA,
                "defecto": parametros_defecto(),
                "ambitos": [list(a) for a in AMBITOS_PLANTILLA_COTIZACION],
            }
        )
