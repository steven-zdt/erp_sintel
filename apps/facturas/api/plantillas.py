"""
API de las plantillas de gobernanza de venta (reglas por naturaleza de factura editables).

/api/v1/facturas/plantillas/ : listar, crear, editar parametros, duplicar (version nueva), activar
(vigente por naturaleza de factura) y eliminar. Lectura para todos los roles, escritura solo ADMIN.
"""

from django.db.models import Count
from drf_spectacular.utils import OpenApiParameter, extend_schema, inline_serializer
from rest_framework import serializers, status
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.core.api.base import BaseModelViewSet
from apps.core.api.mixins import ServiceErrorMixin
from apps.core.api.permissions import IsAdminOrReadOnly
from apps.facturas.choices.ambito_plantilla import AMBITOS_PLANTILLA_FACTURA
from apps.facturas.models import PlantillaFactura
from apps.facturas.services.plantilla_parametros import (
    ESQUEMA,
    ReglasFactura,
    parametros_defecto,
    validar_parametros,
)
from apps.facturas.services.plantilla_service import PlantillaFacturaService, resolver


class PlantillaFacturaSerializer(serializers.ModelSerializer):
    uuid = serializers.UUIDField(read_only=True)
    ambito_display = serializers.CharField(source="get_ambito_display", read_only=True)
    facturas_count = serializers.IntegerField(read_only=True, default=0)
    parametros = serializers.JSONField(required=False)

    class Meta:
        model = PlantillaFactura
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
            "facturas_count",
            "created_at",
            "updated_at",
        ]
        # Sin validadores de unicidad automaticos: el servicio versiona (nombre + version).
        validators = []
        read_only_fields = ["version", "activa", "vigente_desde", "created_at", "updated_at"]

    def to_representation(self, instance):
        datos = super().to_representation(instance)
        datos["parametros"] = ReglasFactura(instance.parametros).datos
        return datos

    def validate_parametros(self, value):
        return validar_parametros(value)


class PlantillaFacturaViewSet(ServiceErrorMixin, BaseModelViewSet):
    serializer_class = PlantillaFacturaSerializer
    permission_classes = [IsAdminOrReadOnly]
    pagination_class = None  # son pocas plantillas: la pantalla las trae todas

    def get_queryset(self):
        return PlantillaFactura.objects.annotate(facturas_count=Count("facturas"))

    def _responder(self, plantilla, codigo=status.HTTP_200_OK):
        plantilla = self.get_queryset().get(pk=plantilla.pk)
        return Response(self.get_serializer(plantilla).data, status=codigo)

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        datos = serializer.validated_data
        plantilla = PlantillaFacturaService.crear(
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
        plantilla = PlantillaFacturaService.actualizar(
            serializer.instance, dict(serializer.validated_data)
        )
        return self._responder(plantilla)

    def destroy(self, request, *args, **kwargs):
        PlantillaFacturaService.eliminar(self.get_object())
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        request=inline_serializer(
            "DuplicarPlantillaFactura", {"nombre": serializers.CharField(required=False)}
        )
    )
    @action(detail=True, methods=["post"], url_path="duplicar")
    def duplicar(self, request, uuid=None):
        """Crea una version nueva (inactiva) con los mismos parametros."""
        plantilla = PlantillaFacturaService.duplicar(
            self.get_object(), (request.data.get("nombre") or None)
        )
        return self._responder(plantilla, status.HTTP_201_CREATED)

    @extend_schema(request=None)
    @action(detail=True, methods=["post"], url_path="activar")
    def activar(self, request, uuid=None):
        """La deja vigente para su naturaleza de factura; la anterior pasa a historica."""
        return self._responder(PlantillaFacturaService.activar(self.get_object()))

    @extend_schema(
        parameters=[OpenApiParameter("tipo", str)],
        responses=inline_serializer(
            "ReglasDeUnaNaturalezaDeFactura",
            {
                "plantilla": serializers.DictField(allow_null=True),
                "parametros": serializers.DictField(),
            },
        ),
    )
    @action(detail=False, methods=["get"], url_path="aplicable")
    def aplicable(self, request):
        """Reglas que aplican a un naturaleza de factura (?tipo=): el formulario de crear las muestra
        antes de enviar."""
        plantilla, reglas = resolver(request.query_params.get("tipo") or None)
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
            "EsquemaPlantillaFactura",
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
        """Campos editables (etiquetas, unidades), valores por defecto y naturalezas de factura."""
        return Response(
            {
                "esquema": ESQUEMA,
                "defecto": parametros_defecto(),
                "ambitos": [list(a) for a in AMBITOS_PLANTILLA_FACTURA],
            }
        )
