"""
API de la conciliacion DIAN (conector DIAN, Fase 2): SOLO LECTURA sobre el ERP.

- POST /api/v1/facturas/conciliacion-dian/        ejecuta una conciliacion de un lote importado
- GET  /api/v1/facturas/conciliacion-dian/        lista de conciliaciones
- GET  /api/v1/facturas/conciliacion-dian/{uuid}/ detalle (conteos y avisos)
- GET  /api/v1/facturas/conciliacion-dian/{uuid}/lineas/?estado=  lineas de resultado

Crear una conciliacion no crea ni modifica facturas, terceros ni asientos.
"""

from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema, extend_schema_field
from rest_framework import serializers, status
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from apps.core.api.base import BaseModelViewSet
from apps.core.api.mixins import ServiceErrorMixin
from apps.core.api.pagination import StandardResultsSetPagination
from apps.core.api.permissions import IsOperadorOrAdmin
from apps.facturas.models import (
    ConciliacionDian,
    ConciliacionDianLinea,
    FacturaImportBatch,
)
from apps.facturas.services.conciliacion_dian_service import ConciliacionDianService
from apps.perfil.services.crud_service import PerfilCRUDService


class ConciliacionDianSerializer(serializers.ModelSerializer):
    batch_uuid = serializers.UUIDField(source="batch.uuid", read_only=True)

    class Meta:
        model = ConciliacionDian
        fields = [
            "uuid",
            "batch_uuid",
            "cobertura",
            "periodo_inicio",
            "periodo_fin",
            "estado",
            "tolerancia_documento",
            "conteos",
            "avisos",
            "created_at",
        ]
        read_only_fields = fields


class ConciliacionDianCrearSerializer(serializers.Serializer):
    batch_uuid = serializers.UUIDField()
    cobertura = serializers.ChoiceField(
        choices=ConciliacionDian.Cobertura.choices, default=ConciliacionDian.Cobertura.PARCIAL
    )
    periodo_inicio = serializers.DateField(required=False, allow_null=True)
    periodo_fin = serializers.DateField(required=False, allow_null=True)


class ConciliacionDianLineaSerializer(serializers.ModelSerializer):
    factura_uuid = serializers.UUIDField(source="factura.uuid", read_only=True, default=None)
    fila = serializers.IntegerField(source="fila.row_number", read_only=True, default=None)
    propuesta = serializers.SerializerMethodField()

    @extend_schema_field(
        {
            "type": "object",
            "nullable": True,
            "properties": {
                "uuid": {"type": "string", "format": "uuid"},
                "tipo": {"type": "string"},
                "estado": {"type": "string"},
            },
        }
    )
    def get_propuesta(self, linea):
        """La propuesta mas reciente de la linea (la viva si la hay), para pintar su estado en la tabla."""
        propuestas = sorted(linea.propuestas.all(), key=lambda p: p.id, reverse=True)
        vivas = [p for p in propuestas if p.estado in ("PENDIENTE", "APROBADA", "APLICADA")]
        elegida = (vivas or propuestas or [None])[0]
        if elegida is None:
            return None
        return {"uuid": str(elegida.uuid), "tipo": elegida.tipo, "estado": elegida.estado}

    class Meta:
        model = ConciliacionDianLinea
        fields = [
            "uuid",
            "fila",
            "factura_uuid",
            "regla",
            "estado",
            "naturaleza",
            "identidad",
            "valores_fuente",
            "valores_erp",
            "diferencias",
            "contabilidad",
            "mensaje",
            "propuesta",
        ]
        read_only_fields = fields


class ConciliacionDianViewSet(ServiceErrorMixin, BaseModelViewSet):
    """Conciliacion solo lectura de un lote importado de la DIAN contra las facturas del ERP."""

    permission_classes = [IsOperadorOrAdmin]
    http_method_names = ["get", "post", "head", "options"]
    pagination_class = StandardResultsSetPagination
    serializer_class = ConciliacionDianSerializer

    def get_queryset(self):
        return ConciliacionDian.objects.select_related("batch").order_by("-created_at")

    @extend_schema(
        request=ConciliacionDianCrearSerializer, responses={201: ConciliacionDianSerializer}
    )
    def create(self, request, *args, **kwargs):
        entrada = ConciliacionDianCrearSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        datos = entrada.validated_data
        try:
            batch = get_object_or_404(FacturaImportBatch, uuid=datos["batch_uuid"])
            conciliacion = ConciliacionDianService.ejecutar(
                batch,
                cobertura=datos["cobertura"],
                periodo_inicio=datos.get("periodo_inicio"),
                periodo_fin=datos.get("periodo_fin"),
                perfil=PerfilCRUDService.perfil_de(request.user),
            )
        except Exception as exc:
            return self.handle_service_error(exc)
        return Response(
            ConciliacionDianSerializer(conciliacion).data, status=status.HTTP_201_CREATED
        )

    @extend_schema(responses=ConciliacionDianLineaSerializer(many=True))
    @action(detail=True, methods=["get"], url_path="lineas")
    def lineas(self, request, uuid=None):
        conciliacion = self.get_object()
        qs = (
            conciliacion.lineas.select_related("fila", "factura")
            .prefetch_related("propuestas")
            .order_by("id")
        )
        estado = request.query_params.get("estado")
        if estado:
            if estado not in ConciliacionDianLinea.Estado.values:
                return self.handle_service_error(ValidationError({"estado": "Estado desconocido."}))
            qs = qs.filter(estado=estado)
        pagina = self.paginate_queryset(qs)
        return self.get_paginated_response(ConciliacionDianLineaSerializer(pagina, many=True).data)
