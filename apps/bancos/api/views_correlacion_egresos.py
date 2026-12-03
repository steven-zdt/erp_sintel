"""
API de la correlacion de EGRESOS (Entrega 2 del plan de Cuentas por Pagar): propuestas de pago a proveedores
a partir de los debitos del extracto.

`ejecutar/` (OPERADOR/ADMIN): `modo=dry_run` informa sin escribir; `modo=proponer` guarda la bandeja (idempotente).
Ninguno crea pagos. La bandeja se revisa con `confirmar/`, `rechazar/` (motivo obligatorio) y `revertir/`; despues
`aplicar/` abona la CxP por las aplicaciones de Bancos (con la fecha del movimiento) y `reintentar-aplicacion/`
reintenta lo que quedo pendiente. Estado no permitido: 409 `estado_no_permitido`.
"""

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.decorators import action
from rest_framework.exceptions import MethodNotAllowed
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.bancos.models import PropuestaPagoProveedor
from apps.bancos.services.correlacion_egresos_service import CorrelacionEgresosService
from apps.core.api.base import BaseModelViewSet
from apps.core.api.eliminacion import EliminacionEnCascadaMixin
from apps.core.api.mixins import ServiceErrorMixin
from apps.core.api.pagination import StandardResultsSetPagination
from apps.core.api.permissions import IsAdminRole, IsOperadorOrAdminOrReadOnly


class EgresosEjecutarSerializer(serializers.Serializer):
    modo = serializers.CharField(required=False, default="dry_run")

    def validate_modo(self, valor):
        if valor not in ("dry_run", "proponer"):
            raise serializers.ValidationError("Use uno de: dry_run, proponer.")
        return valor


class EgresosRevisionSerializer(serializers.Serializer):
    motivo = serializers.CharField(required=False, allow_blank=True, default="", max_length=2000)


class PropuestaPagoProveedorSerializer(serializers.ModelSerializer):
    transaccion_uuid = serializers.UUIDField(source="transaccion.uuid", read_only=True)
    fecha_movimiento = serializers.DateField(source="transaccion.fecha", read_only=True)
    descripcion = serializers.CharField(source="transaccion.descripcion", read_only=True)
    revisado_por_nombre = serializers.SerializerMethodField()
    aplicado_por_nombre = serializers.SerializerMethodField()

    class Meta:
        model = PropuestaPagoProveedor
        fields = [
            "uuid",
            "estado",
            "estado_aplicacion",
            "resultado",
            "transaccion_uuid",
            "fecha_movimiento",
            "descripcion",
            "proveedor_uuid",
            "proveedor_nombre",
            "valor_movimiento",
            "asignaciones",
            "motivo_estado",
            "revisado_por_nombre",
            "revisado_en",
            "aplicado_por_nombre",
            "aplicado_en",
            "created_at",
        ]
        read_only_fields = fields

    @staticmethod
    def _nombre(perfil) -> str | None:
        user = getattr(perfil, "user", None)
        return (user.get_full_name() or user.get_username()) if user else None

    def get_revisado_por_nombre(self, obj) -> str | None:
        return self._nombre(obj.revisado_por)

    def get_aplicado_por_nombre(self, obj) -> str | None:
        return self._nombre(obj.aplicado_por)


class PropuestaPagoProveedorDetalleSerializer(PropuestaPagoProveedorSerializer):
    class Meta(PropuestaPagoProveedorSerializer.Meta):
        fields = [*PropuestaPagoProveedorSerializer.Meta.fields, "evidencia", "historial"]
        read_only_fields = fields


class CorrelacionEgresosEjecutarView(APIView):
    permission_classes = [IsOperadorOrAdminOrReadOnly]

    @extend_schema(request=EgresosEjecutarSerializer, responses={200: OpenApiTypes.OBJECT})
    def post(self, request):
        ser = EgresosEjecutarSerializer(data=request.data)
        if not ser.is_valid():
            return Response(ser.errors, status=status.HTTP_422_UNPROCESSABLE_ENTITY)
        from apps.perfil.services.crud_service import PerfilCRUDService

        return Response(
            CorrelacionEgresosService.proponer(
                perfil=PerfilCRUDService.perfil_de(request.user),
                dry_run=ser.validated_data["modo"] == "dry_run",
            )
        )


class PropuestaPagoProveedorViewSet(EliminacionEnCascadaMixin, ServiceErrorMixin, BaseModelViewSet):
    """Bandeja de propuestas de pago a proveedores (por defecto las abiertas; `estado=TODAS` para todas)."""

    queryset = PropuestaPagoProveedor.objects.all()
    serializer_class = PropuestaPagoProveedorSerializer
    http_method_names = ["get", "post", "delete", "head", "options"]
    pagination_class = StandardResultsSetPagination
    renderer_classes = [JSONRenderer]
    permission_classes = [IsOperadorOrAdminOrReadOnly]

    def get_serializer_class(self):
        return (
            PropuestaPagoProveedorDetalleSerializer
            if self.action == "retrieve"
            else PropuestaPagoProveedorSerializer
        )

    def get_queryset(self):
        qs = PropuestaPagoProveedor.objects.select_related(
            "transaccion", "revisado_por__user", "aplicado_por__user"
        ).order_by("transaccion__fecha", "id")
        if self.action != "list":
            return qs
        estado = (self.request.query_params.get("estado") or "PROPUESTA").upper()
        if estado != "TODAS":
            qs = qs.filter(estado=estado)
        aplicacion = (self.request.query_params.get("aplicacion") or "").upper()
        if aplicacion:
            qs = qs.filter(estado_aplicacion=aplicacion)
        return qs

    @extend_schema(
        parameters=[
            OpenApiParameter("estado", OpenApiTypes.STR, required=False),
            OpenApiParameter("aplicacion", OpenApiTypes.STR, required=False),
        ]
    )
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @extend_schema(exclude=True)  # las crea el motor con ejecutar/ modo=proponer
    def create(self, request, *args, **kwargs):
        raise MethodNotAllowed("POST")

    def _revisar(self, request, accion):
        from apps.perfil.services.crud_service import PerfilCRUDService

        ser = EgresosRevisionSerializer(data=request.data)
        if not ser.is_valid():
            return Response(ser.errors, status=status.HTTP_422_UNPROCESSABLE_ENTITY)
        propuesta = self.get_object()
        try:
            accion(
                propuesta, PerfilCRUDService.perfil_de(request.user), ser.validated_data["motivo"]
            )
        except serializers.ValidationError as exc:
            return self.handle_service_error(exc)
        propuesta = self.get_queryset().get(pk=propuesta.pk)
        return Response(PropuestaPagoProveedorDetalleSerializer(propuesta).data)

    @extend_schema(
        request=EgresosRevisionSerializer, responses={200: PropuestaPagoProveedorDetalleSerializer}
    )
    @action(detail=True, methods=["post"])
    def confirmar(self, request, uuid=None):
        return self._revisar(request, CorrelacionEgresosService.confirmar)

    @extend_schema(
        request=EgresosRevisionSerializer, responses={200: PropuestaPagoProveedorDetalleSerializer}
    )
    @action(detail=True, methods=["post"])
    def rechazar(self, request, uuid=None):
        return self._revisar(request, CorrelacionEgresosService.rechazar)

    @extend_schema(
        request=EgresosRevisionSerializer, responses={200: PropuestaPagoProveedorDetalleSerializer}
    )
    @action(detail=True, methods=["post"])
    def revertir(self, request, uuid=None):
        return self._revisar(request, CorrelacionEgresosService.revertir)

    @extend_schema(
        request=EgresosRevisionSerializer, responses={200: PropuestaPagoProveedorDetalleSerializer}
    )
    @action(detail=True, methods=["post"], url_path="aplicar", permission_classes=[IsAdminRole])
    def aplicar(self, request, uuid=None):
        """Abona la CxP por el reparto de una propuesta CONFIRMADA (una sola vez), con la fecha del movimiento."""
        return self._revisar(request, CorrelacionEgresosService.aplicar)

    @extend_schema(
        request=EgresosRevisionSerializer, responses={200: PropuestaPagoProveedorDetalleSerializer}
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="reintentar-aplicacion",
        permission_classes=[IsAdminRole],
    )
    def reintentar_aplicacion(self, request, uuid=None):
        return self._revisar(request, CorrelacionEgresosService.reintentar)
