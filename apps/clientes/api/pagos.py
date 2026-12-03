"""Cobros y notas de cartera: consulta y eliminacion (solo ADMIN, en cascada)."""

from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import serializers

from apps.clientes.api.serializers import PagoClienteSerializer
from apps.clientes.models import CarteraNota, PagoCliente
from apps.core.api.base import BaseModelViewSet
from apps.core.api.eliminacion import EliminacionEnCascadaMixin
from apps.core.api.permissions import IsAdminOrReadOnly


class NotaDeCarteraSerializer(serializers.ModelSerializer):
    cartera_uuid = serializers.UUIDField(source="cartera.uuid", read_only=True)

    class Meta:
        model = CarteraNota
        fields = ["uuid", "cartera_uuid", "tipo", "texto", "created_at"]
        read_only_fields = fields


@extend_schema_view(
    list=extend_schema(operation_id="clientes_pagos_list"),
    retrieve=extend_schema(operation_id="clientes_pagos_retrieve"),
)
class PagoClienteViewSet(EliminacionEnCascadaMixin, BaseModelViewSet):
    """Cobros registrados. Eliminar uno devuelve el saldo a la cartera y a la factura."""

    serializer_class = PagoClienteSerializer
    permission_classes = [IsAdminOrReadOnly]
    http_method_names = ["get", "delete", "head", "options"]

    def get_queryset(self):
        return PagoCliente.objects.select_related(
            "cartera", "reversa_de", "registrado_por__user", "confirmado_por__user"
        ).order_by("-fecha", "-id")


@extend_schema_view(
    list=extend_schema(operation_id="clientes_notas_cartera_list"),
    retrieve=extend_schema(operation_id="clientes_notas_cartera_retrieve"),
    destroy=extend_schema(operation_id="clientes_notas_cartera_destroy"),
)
class CarteraNotaViewSet(EliminacionEnCascadaMixin, BaseModelViewSet):
    serializer_class = NotaDeCarteraSerializer
    permission_classes = [IsAdminOrReadOnly]
    http_method_names = ["get", "delete", "head", "options"]

    def get_queryset(self):
        return CarteraNota.objects.select_related("cartera").order_by("-created_at")
