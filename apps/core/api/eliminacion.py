"""API de la eliminacion en cascada: DELETE borra todo lo ligado y `vista-previa-eliminacion` lo anuncia."""

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.core import eliminacion
from apps.core.api.permissions import IsAdminRole


class RegistroEliminadoSerializer(serializers.Serializer):
    modelo = serializers.CharField()
    nombre = serializers.CharField()
    cantidad = serializers.IntegerField()
    ejemplos = serializers.ListField(child=serializers.CharField())


class ResumenEliminacionSerializer(serializers.Serializer):
    total = serializers.IntegerField()
    registros = RegistroEliminadoSerializer(many=True)
    avisos = serializers.ListField(child=serializers.CharField())
    copia = serializers.CharField(required=False, help_text="Archivo de respaldo (solo al borrar).")


class EliminacionEnCascadaMixin:
    """Va ANTES de las demas clases del ViewSet. Solo ADMIN (decision del usuario 2026-11-30)."""

    def get_permissions(self):
        if self.action in ("destroy", "vista_previa_eliminacion"):
            return [IsAdminRole()]
        return super().get_permissions()

    def objeto_a_eliminar(self):
        return self.get_object()

    @extend_schema(responses={200: ResumenEliminacionSerializer})
    @action(detail=True, methods=["get"], url_path="vista-previa-eliminacion")
    def vista_previa_eliminacion(self, request, *args, **kwargs):
        """Que se borraria con DELETE, sin borrar nada."""
        return Response(eliminacion.vista_previa(self.objeto_a_eliminar(), request.user))

    @extend_schema(request=None, responses={200: ResumenEliminacionSerializer})
    def destroy(self, request, *args, **kwargs):
        """Borra el registro con todo lo que depende de el y su contabilidad."""
        return Response(eliminacion.eliminar_en_cascada(self.objeto_a_eliminar(), request.user))
