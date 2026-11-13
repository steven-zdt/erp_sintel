"""
API de la bandeja de REVISION MANUAL de facturas con fecha de emision no confiable (PLAN_ACCION_PARSEO).

- GET  /api/v1/facturas/revision-manual/?estado=&motivo=&origen=      listar (sin el XML)
- GET  /api/v1/facturas/revision-manual/resumen/                        conteos por estado y motivo
- GET  /api/v1/facturas/revision-manual/{uuid}/                         detalle con historial
- GET  /api/v1/facturas/revision-manual/{uuid}/xml/                     XML original (texto)
- POST /api/v1/facturas/revision-manual/{uuid}/corregir/                fecha + fuente + referencia + motivo
- POST /api/v1/facturas/revision-manual/{uuid}/descartar/               motivo
ADMIN y OPERADOR (VISOR 403). Sin soporte verificable la fecha NO se acepta.
"""

from django.db.models import Count
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.core.api.base import BaseModelViewSet
from apps.core.api.mixins import ServiceErrorMixin
from apps.core.api.pagination import StandardResultsSetPagination
from apps.core.api.permissions import IsOperadorOrAdmin
from apps.facturas.models import FacturaRevisionManual
from apps.facturas.services.revision_manual_service import (
    FUENTES,
    RevisionManualFacturaService,
)
from apps.perfil.services.crud_service import PerfilCRUDService


class RevisionManualSerializer(serializers.ModelSerializer):
    resuelto_por = serializers.SerializerMethodField()
    factura_uuid = serializers.UUIDField(source="factura.uuid", read_only=True, default=None)

    def get_resuelto_por(self, rev) -> str:
        return (rev.resuelto_por.user.email or "") if rev.resuelto_por is not None else ""

    class Meta:
        model = FacturaRevisionManual
        fields = [
            "uuid",
            "origen",
            "nombre_archivo",
            "procedencia",
            "motivo",
            "valor_extraido",
            "numero",
            "cufe",
            "emisor_nit",
            "estado",
            "intentos",
            "fecha_confirmada",
            "fuente_soporte",
            "referencia_soporte",
            "motivo_correccion",
            "resuelto_por",
            "resuelto_at",
            "factura_uuid",
            "created_at",
        ]
        read_only_fields = fields


class RevisionManualDetalleSerializer(RevisionManualSerializer):
    class Meta(RevisionManualSerializer.Meta):
        fields = [*RevisionManualSerializer.Meta.fields, "historial"]
        read_only_fields = fields


class CorregirSerializer(serializers.Serializer):
    fecha_emision = serializers.CharField(
        max_length=40, help_text="AAAA-MM-DD (fecha del documento)"
    )
    fuente_soporte = serializers.ChoiceField(choices=[(f, f) for f in FUENTES])
    referencia_soporte = serializers.CharField(max_length=2000)
    motivo = serializers.CharField(max_length=2000)


class ResumenRevisionSerializer(serializers.Serializer):
    pendientes = serializers.IntegerField()
    detalle = serializers.ListField(child=serializers.DictField())


class XmlRevisionSerializer(serializers.Serializer):
    nombre_archivo = serializers.CharField()
    xml_text = serializers.CharField()


class ResultadoCorreccionSerializer(serializers.Serializer):
    uuid = serializers.CharField(required=False)
    numero = serializers.CharField(required=False)
    error = serializers.CharField(required=False)
    message = serializers.CharField(required=False)
    errores = serializers.DictField(required=False)


class DescartarSerializer(serializers.Serializer):
    motivo = serializers.CharField(min_length=10, max_length=2000)


class FacturaRevisionManualViewSet(ServiceErrorMixin, BaseModelViewSet):
    """Facturas retenidas en Facturas por fecha de emision ausente, invalida o ilegible."""

    permission_classes = [IsOperadorOrAdmin]
    http_method_names = ["get", "post", "head", "options"]
    pagination_class = StandardResultsSetPagination
    serializer_class = RevisionManualSerializer
    queryset = FacturaRevisionManual.objects.all()

    @extend_schema(exclude=True)
    def create(self, request, *args, **kwargs):
        """Las filas las crea el sistema al rechazar un XML por su fecha; nunca a mano."""
        return Response(
            {"error": "metodo_no_permitido", "message": "Estas revisiones las crea el sistema."},
            status=405,
        )

    def get_serializer_class(self):
        return (
            RevisionManualDetalleSerializer
            if self.action == "retrieve"
            else RevisionManualSerializer
        )

    def get_queryset(self):
        qs = FacturaRevisionManual.objects.select_related("resuelto_por__user", "factura").defer(
            "xml_text", "dto"
        )
        params = self.request.query_params
        for campo, valores in (
            ("estado", FacturaRevisionManual.Estado.values),
            ("motivo", FacturaRevisionManual.Motivo.values),
            ("origen", FacturaRevisionManual.Origen.values),
        ):
            valor = params.get(campo)
            if valor:
                qs = qs.filter(**{campo: valor}) if valor in valores else qs.none()
        return qs.order_by("-created_at")

    @extend_schema(responses={200: ResumenRevisionSerializer})
    @action(detail=False, methods=["get"], url_path="resumen")
    def resumen(self, request):
        filas = FacturaRevisionManual.objects.values("estado", "motivo").annotate(n=Count("id"))
        pendientes = sum(f["n"] for f in filas if f["estado"] == "PENDIENTE")
        return Response({"pendientes": pendientes, "detalle": list(filas)})

    @extend_schema(responses={200: XmlRevisionSerializer})
    @action(detail=True, methods=["get"], url_path="xml")
    def xml(self, request, uuid=None):
        rev = FacturaRevisionManual.objects.only("uuid", "xml_text", "nombre_archivo").get(
            uuid=uuid
        )
        return Response({"nombre_archivo": rev.nombre_archivo, "xml_text": rev.xml_text})

    @extend_schema(request=CorregirSerializer, responses={200: ResultadoCorreccionSerializer})
    @action(detail=True, methods=["post"], url_path="corregir")
    def corregir(self, request, uuid=None):
        try:
            entrada = CorregirSerializer(data=request.data)
            entrada.is_valid(raise_exception=True)
            d = entrada.validated_data
            rev = self.get_object()
            payload, code = RevisionManualFacturaService.corregir(
                rev,
                fecha=d["fecha_emision"],
                fuente=d["fuente_soporte"],
                referencia=d["referencia_soporte"],
                motivo=d["motivo"],
                perfil=PerfilCRUDService.perfil_de(request.user),
            )
        except Exception as exc:
            return self.handle_service_error(exc)
        return Response(payload, status=code)

    @extend_schema(request=DescartarSerializer, responses=RevisionManualSerializer)
    @action(detail=True, methods=["post"], url_path="descartar")
    def descartar(self, request, uuid=None):
        try:
            entrada = DescartarSerializer(data=request.data)
            entrada.is_valid(raise_exception=True)
            rev = self.get_object()
            rev = RevisionManualFacturaService.descartar(
                rev,
                motivo=entrada.validated_data["motivo"],
                perfil=PerfilCRUDService.perfil_de(request.user),
            )
        except ValueError as exc:
            return Response({"error": "estado_no_permitido", "message": str(exc)}, status=409)
        except Exception as exc:
            return self.handle_service_error(exc)
        return Response(RevisionManualSerializer(rev).data)
