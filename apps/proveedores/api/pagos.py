"""Pagos a proveedores y solicitudes de pago: consulta y eliminacion (solo ADMIN, en cascada)."""

from drf_spectacular.utils import extend_schema, extend_schema_view

from apps.core.api.base import BaseModelViewSet
from apps.core.api.eliminacion import EliminacionEnCascadaMixin
from apps.core.api.pagination import StandardResultsSetPagination
from apps.core.api.permissions import IsAdminOrReadOnly
from apps.proveedores.api.serializers import (
    PagoProveedorSerializer,
    SolicitudPagoProveedorSerializer,
)
from apps.proveedores.models import PagoProveedor, SolicitudPagoProveedor


@extend_schema_view(
    list=extend_schema(operation_id="proveedores_pagos_list"),
    retrieve=extend_schema(operation_id="proveedores_pagos_retrieve"),
    destroy=extend_schema(operation_id="proveedores_pagos_destroy"),
)
class PagoProveedorViewSet(EliminacionEnCascadaMixin, BaseModelViewSet):
    """Pagos registrados. Eliminar uno devuelve el saldo a la cuenta por pagar y a la factura."""

    queryset = PagoProveedor.objects.none()
    serializer_class = PagoProveedorSerializer
    pagination_class = StandardResultsSetPagination
    permission_classes = [IsAdminOrReadOnly]
    http_method_names = ["get", "delete", "head", "options"]

    def get_queryset(self):
        return PagoProveedor.objects.select_related(
            "cuenta_pagar", "reversa_de", "registrado_por__user", "confirmado_por__user"
        ).order_by("-fecha", "-id")


@extend_schema_view(
    list=extend_schema(operation_id="proveedores_solicitudes_pago_list"),
    retrieve=extend_schema(operation_id="proveedores_solicitudes_pago_retrieve"),
    destroy=extend_schema(operation_id="proveedores_solicitudes_pago_destroy"),
)
class SolicitudPagoProveedorViewSet(EliminacionEnCascadaMixin, BaseModelViewSet):
    queryset = SolicitudPagoProveedor.objects.none()
    serializer_class = SolicitudPagoProveedorSerializer
    pagination_class = StandardResultsSetPagination
    permission_classes = [IsAdminOrReadOnly]
    http_method_names = ["get", "delete", "head", "options"]

    def get_queryset(self):
        return SolicitudPagoProveedor.objects.select_related("proveedor", "solicitante__user")
