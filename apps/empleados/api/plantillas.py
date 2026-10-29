"""
API de las plantillas normativas de liquidacion (reglas laborales editables).

/api/v1/empleados/plantillas-liquidacion/ : listar, crear, editar parametros, duplicar (version
nueva), activar (vigente por ambito) y eliminar. Lectura para ADMIN y OPERADOR, escritura solo ADMIN.
"""

from django.db.models import Count
from drf_spectacular.utils import OpenApiParameter, extend_schema, inline_serializer
from rest_framework import serializers, status
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.core.api.base import BaseModelViewSet
from apps.core.api.mixins import ServiceErrorMixin
from apps.core.api.permissions import IsAdminOrOperadorReadOnly
from apps.empleados.models import PlantillaLiquidacion
from apps.empleados.services.plantilla_parametros import (
    ESQUEMA,
    ParametrosNormativos,
    parametros_defecto,
    validar_parametros,
)
from apps.empleados.services.plantilla_service import PlantillaLiquidacionService


class PlantillaLiquidacionSerializer(serializers.ModelSerializer):
    uuid = serializers.UUIDField(read_only=True)
    ambito_display = serializers.CharField(source="get_ambito_display", read_only=True)
    liquidaciones_count = serializers.IntegerField(read_only=True, default=0)
    parametros = serializers.JSONField(required=False)

    class Meta:
        model = PlantillaLiquidacion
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
            "liquidaciones_count",
            "created_at",
            "updated_at",
        ]
        # Sin validadores de unicidad automaticos: el servicio versiona (nombre + version).
        validators = []
        read_only_fields = ["version", "activa", "vigente_desde", "created_at", "updated_at"]

    def to_representation(self, instance):
        datos = super().to_representation(instance)
        # Completa lo que la plantilla no fija (p. ej. el SMMLV que sigue a la configuracion)
        # para que la pantalla muestre el valor que de verdad se aplica.
        datos["parametros"] = ParametrosNormativos(instance.parametros).datos
        return datos

    def validate_parametros(self, value):
        return validar_parametros(value)


class PlantillaLiquidacionViewSet(ServiceErrorMixin, BaseModelViewSet):
    serializer_class = PlantillaLiquidacionSerializer
    permission_classes = [IsAdminOrOperadorReadOnly]
    pagination_class = None  # son pocas plantillas: la pantalla las trae todas

    def get_queryset(self):
        return PlantillaLiquidacion.objects.annotate(liquidaciones_count=Count("liquidaciones"))

    def _responder(self, plantilla, codigo=status.HTTP_200_OK):
        plantilla = self.get_queryset().get(pk=plantilla.pk)
        return Response(self.get_serializer(plantilla).data, status=codigo)

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        datos = serializer.validated_data
        plantilla = PlantillaLiquidacionService.crear(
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
        plantilla = PlantillaLiquidacionService.actualizar(
            serializer.instance, dict(serializer.validated_data)
        )
        return self._responder(plantilla)

    def destroy(self, request, *args, **kwargs):
        PlantillaLiquidacionService.eliminar(self.get_object())
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        request=inline_serializer(
            "DuplicarPlantilla", {"nombre": serializers.CharField(required=False)}
        )
    )
    @action(detail=True, methods=["post"], url_path="duplicar")
    def duplicar(self, request, uuid=None):
        """Crea una version nueva (inactiva) con los mismos parametros."""
        plantilla = PlantillaLiquidacionService.duplicar(
            self.get_object(), (request.data.get("nombre") or None)
        )
        return self._responder(plantilla, status.HTTP_201_CREATED)

    @extend_schema(request=None)
    @action(detail=True, methods=["post"], url_path="activar")
    def activar(self, request, uuid=None):
        """La deja vigente para su ambito; la anterior pasa a historica."""
        return self._responder(PlantillaLiquidacionService.activar(self.get_object()))

    @extend_schema(
        parameters=[OpenApiParameter("ambito", str)],
        responses=inline_serializer(
            "EsquemaPlantilla",
            {
                "esquema": serializers.ListField(child=serializers.DictField()),
                "defecto": serializers.DictField(),
            },
        ),
    )
    @action(detail=False, methods=["get"], url_path="esquema")
    def esquema(self, request):
        """Campos editables (etiquetas, unidades, limites) y valores por defecto: la pantalla
        arma el formulario a partir de esto."""
        return Response({"esquema": ESQUEMA, "defecto": parametros_defecto()})
