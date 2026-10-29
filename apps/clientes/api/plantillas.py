"""
API de las plantillas de gobernanza de cliente (reglas por tipo de persona editables).

/api/v1/clientes/plantillas/ : listar, crear, editar parametros, duplicar (version nueva), activar
(vigente por tipo de persona) y eliminar. Lectura para todos los roles, escritura solo ADMIN.
"""

from django.db.models import Count
from drf_spectacular.utils import OpenApiParameter, extend_schema, inline_serializer
from rest_framework import serializers, status
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.clientes.choices.ambito_plantilla import AMBITOS_PLANTILLA_CLIENTE
from apps.clientes.models import PlantillaCliente
from apps.clientes.services.plantilla_parametros import (
    ESQUEMA,
    ReglasCliente,
    parametros_defecto,
    validar_parametros,
)
from apps.clientes.services.plantilla_service import PlantillaClienteService, resolver
from apps.core.api.base import BaseModelViewSet
from apps.core.api.mixins import ServiceErrorMixin
from apps.core.api.permissions import IsAdminOrReadOnly


class PlantillaClienteSerializer(serializers.ModelSerializer):
    uuid = serializers.UUIDField(read_only=True)
    ambito_display = serializers.CharField(source="get_ambito_display", read_only=True)
    clientes_count = serializers.IntegerField(read_only=True, default=0)
    parametros = serializers.JSONField(required=False)

    class Meta:
        model = PlantillaCliente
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
            "clientes_count",
            "created_at",
            "updated_at",
        ]
        # Sin validadores de unicidad automaticos: el servicio versiona (nombre + version).
        validators = []
        read_only_fields = ["version", "activa", "vigente_desde", "created_at", "updated_at"]

    def to_representation(self, instance):
        datos = super().to_representation(instance)
        datos["parametros"] = ReglasCliente(instance.parametros, instance.ambito).datos
        return datos

    def validate_parametros(self, value):
        ambito = self.instance.ambito if self.instance else self.initial_data.get("ambito")
        return validar_parametros(value, ambito)


class PlantillaClienteViewSet(ServiceErrorMixin, BaseModelViewSet):
    serializer_class = PlantillaClienteSerializer
    permission_classes = [IsAdminOrReadOnly]
    pagination_class = None  # son pocas plantillas: la pantalla las trae todas

    def get_queryset(self):
        return PlantillaCliente.objects.annotate(clientes_count=Count("clientes"))

    def _responder(self, plantilla, codigo=status.HTTP_200_OK):
        plantilla = self.get_queryset().get(pk=plantilla.pk)
        return Response(self.get_serializer(plantilla).data, status=codigo)

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        datos = serializer.validated_data
        plantilla = PlantillaClienteService.crear(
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
        plantilla = PlantillaClienteService.actualizar(
            serializer.instance, dict(serializer.validated_data)
        )
        return self._responder(plantilla)

    def destroy(self, request, *args, **kwargs):
        PlantillaClienteService.eliminar(self.get_object())
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        request=inline_serializer(
            "DuplicarPlantillaCliente", {"nombre": serializers.CharField(required=False)}
        )
    )
    @action(detail=True, methods=["post"], url_path="duplicar")
    def duplicar(self, request, uuid=None):
        """Crea una version nueva (inactiva) con los mismos parametros."""
        plantilla = PlantillaClienteService.duplicar(
            self.get_object(), (request.data.get("nombre") or None)
        )
        return self._responder(plantilla, status.HTTP_201_CREATED)

    @extend_schema(request=None)
    @action(detail=True, methods=["post"], url_path="activar")
    def activar(self, request, uuid=None):
        """La deja vigente para su tipo de persona; la anterior pasa a historica."""
        return self._responder(PlantillaClienteService.activar(self.get_object()))

    @extend_schema(
        parameters=[OpenApiParameter("tipo_persona", str)],
        responses=inline_serializer(
            "ReglasDeUnTipoDePersona",
            {
                "plantilla": serializers.DictField(allow_null=True),
                "parametros": serializers.DictField(),
            },
        ),
    )
    @action(detail=False, methods=["get"], url_path="aplicable")
    def aplicable(self, request):
        """Reglas que aplican a un tipo de persona (?tipo_persona=NATURAL|JURIDICA): el formulario de crear las muestra
        antes de enviar."""
        plantilla, reglas = resolver(request.query_params.get("tipo_persona") or None)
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
            "EsquemaPlantillaCliente",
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
        """Campos editables (etiquetas, unidades), valores por defecto y tipos de cliente."""
        return Response(
            {
                "esquema": ESQUEMA,
                "defecto": parametros_defecto(),
                "ambitos": [list(a) for a in AMBITOS_PLANTILLA_CLIENTE],
            }
        )
