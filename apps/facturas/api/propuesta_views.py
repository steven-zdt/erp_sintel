"""
API de propuestas de correccion DIAN (conector DIAN, Fase 4). Registra y resuelve decisiones; NO modifica el ERP.

- POST /api/v1/facturas/propuestas-dian/                 crear una propuesta sobre una linea de conciliacion
- GET  /api/v1/facturas/propuestas-dian/?estado=&conciliacion=   listar
- GET  /api/v1/facturas/propuestas-dian/{uuid}/          detalle con su bitacora
- POST /api/v1/facturas/propuestas-dian/{uuid}/aprobar|rechazar|cancelar/
Crear y cancelar: ADMIN u OPERADOR. Aprobar y rechazar: solo ADMIN.
"""

import uuid as uuid_module

from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from apps.core.api.base import BaseModelViewSet
from apps.core.api.mixins import ServiceErrorMixin
from apps.core.api.pagination import StandardResultsSetPagination
from apps.core.api.permissions import IsAdminRole, IsOperadorOrAdmin
from apps.facturas.models import (
    ConciliacionDianLinea,
    PropuestaCorreccion,
    PropuestaCorreccionEvento,
)
from apps.facturas.services.aplicacion_dian_service import AplicacionDianService
from apps.facturas.services.propuesta_dian_service import PropuestaDianService
from apps.perfil.services.crud_service import PerfilCRUDService


class PropuestaEventoSerializer(serializers.ModelSerializer):
    actor = serializers.SerializerMethodField()

    def get_actor(self, evento) -> str:
        perfil = evento.actor
        return (perfil.user.email or "") if perfil is not None else ""

    class Meta:
        model = PropuestaCorreccionEvento
        fields = ["accion", "estado_anterior", "estado_posterior", "detalle", "actor", "created_at"]
        read_only_fields = fields


class PropuestaCorreccionSerializer(serializers.ModelSerializer):
    linea_uuid = serializers.UUIDField(source="linea.uuid", read_only=True)
    conciliacion_uuid = serializers.UUIDField(source="linea.conciliacion.uuid", read_only=True)
    creada_por = serializers.SerializerMethodField()
    resuelta_por = serializers.SerializerMethodField()

    def _correo(self, perfil) -> str:
        return (perfil.user.email or "") if perfil is not None else ""

    def get_creada_por(self, p) -> str:
        return self._correo(p.creada_por)

    def get_resuelta_por(self, p) -> str:
        return self._correo(p.resuelta_por)

    class Meta:
        model = PropuestaCorreccion
        fields = [
            "uuid",
            "linea_uuid",
            "conciliacion_uuid",
            "tipo",
            "estado",
            "motivo",
            "valores_actuales",
            "valores_propuestos",
            "evidencia",
            "advertencias",
            "creada_por",
            "resuelta_por",
            "resuelta_en",
            "motivo_resolucion",
            "resultado",
            "created_at",
        ]
        read_only_fields = fields


class PropuestaCorreccionDetalleSerializer(PropuestaCorreccionSerializer):
    eventos = PropuestaEventoSerializer(many=True, read_only=True)

    class Meta(PropuestaCorreccionSerializer.Meta):
        fields = [*PropuestaCorreccionSerializer.Meta.fields, "eventos"]
        read_only_fields = fields


class PropuestaCrearSerializer(serializers.Serializer):
    linea_uuid = serializers.UUIDField()
    tipo = serializers.ChoiceField(choices=PropuestaCorreccion.Tipo.choices)
    motivo = serializers.CharField(max_length=2000)
    campos = serializers.ListField(
        child=serializers.CharField(max_length=30), required=False, allow_empty=False
    )


class PropuestaResolverSerializer(serializers.Serializer):
    motivo = serializers.CharField(max_length=2000, required=False, allow_blank=True, default="")


class PropuestaCorreccionViewSet(ServiceErrorMixin, BaseModelViewSet):
    """Propuestas de correccion sobre las lineas de una conciliacion DIAN."""

    permission_classes = [IsOperadorOrAdmin]
    http_method_names = ["get", "post", "head", "options"]
    pagination_class = StandardResultsSetPagination
    serializer_class = PropuestaCorreccionSerializer

    def get_permissions(self):
        if self.action in ("aprobar", "rechazar", "aplicar"):
            return [IsAdminRole()]
        return super().get_permissions()

    def get_serializer_class(self):
        if self.action == "retrieve":
            return PropuestaCorreccionDetalleSerializer
        return PropuestaCorreccionSerializer

    def get_queryset(self):
        qs = PropuestaCorreccion.objects.select_related(
            "linea__conciliacion", "linea__factura", "creada_por__user", "resuelta_por__user"
        )
        if self.action == "retrieve":
            qs = qs.prefetch_related("eventos__actor__user")
        params = self.request.query_params
        estado = params.get("estado")
        if estado:
            qs = (
                qs.filter(estado=estado)
                if estado in PropuestaCorreccion.Estado.values
                else qs.none()
            )
        conciliacion = params.get("conciliacion")
        if conciliacion:
            try:
                qs = qs.filter(linea__conciliacion__uuid=uuid_module.UUID(conciliacion))
            except ValueError:  # uuid mal formado: sin resultados, no 500
                qs = qs.none()
        return qs.order_by("-created_at")

    def _perfil(self):
        return PerfilCRUDService.perfil_de(self.request.user)

    @extend_schema(request=PropuestaCrearSerializer, responses={201: PropuestaCorreccionSerializer})
    def create(self, request, *args, **kwargs):
        entrada = PropuestaCrearSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        datos = entrada.validated_data
        try:
            linea = get_object_or_404(
                ConciliacionDianLinea.objects.select_related(
                    "conciliacion__batch", "factura", "fila"
                ),
                uuid=datos["linea_uuid"],
            )
            propuesta = PropuestaDianService.crear(
                linea,
                tipo=datos["tipo"],
                motivo=datos["motivo"],
                campos=datos.get("campos"),
                perfil=self._perfil(),
                user=request.user,
            )
        except Exception as exc:
            return self.handle_service_error(exc)
        return Response(
            PropuestaCorreccionSerializer(propuesta).data, status=status.HTTP_201_CREATED
        )

    def _resolver(self, request, metodo, servicio=PropuestaDianService, **extra):
        try:
            propuesta = self.get_object()
            resuelta = getattr(servicio, metodo)(
                propuesta, perfil=self._perfil(), user=request.user, **extra
            )
        except Exception as exc:
            return self.handle_service_error(exc)
        return Response(PropuestaCorreccionSerializer(resuelta).data)

    @extend_schema(request=PropuestaResolverSerializer, responses=PropuestaCorreccionSerializer)
    @action(detail=True, methods=["post"], url_path="aprobar")
    def aprobar(self, request, uuid=None):
        entrada = PropuestaResolverSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        return self._resolver(request, "aprobar", nota=entrada.validated_data["motivo"])

    @extend_schema(request=PropuestaResolverSerializer, responses=PropuestaCorreccionSerializer)
    @action(detail=True, methods=["post"], url_path="rechazar")
    def rechazar(self, request, uuid=None):
        entrada = PropuestaResolverSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        motivo = entrada.validated_data["motivo"]
        if not motivo.strip():
            return self.handle_service_error(
                ValidationError({"motivo": "Indica por que se rechaza."})
            )
        return self._resolver(request, "rechazar", motivo=motivo)

    @extend_schema(request=None, responses=PropuestaCorreccionSerializer)
    @action(detail=True, methods=["post"], url_path="cancelar")
    def cancelar(self, request, uuid=None):
        return self._resolver(request, "cancelar")

    @extend_schema(request=None, responses=PropuestaCorreccionSerializer)
    @action(detail=True, methods=["post"], url_path="aplicar")
    def aplicar(self, request, uuid=None):
        """Aplica una propuesta APROBADA (solo ADMIN): unico camino por el que una propuesta toca el ERP."""
        return self._resolver(request, "aplicar", servicio=AplicacionDianService)
