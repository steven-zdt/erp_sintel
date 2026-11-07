"""
"Mis solicitudes" (G7-04 / D4): vista de SOLO LECTURA para que quien envio algo a aprobacion (el
OPERADOR) sepa en que quedo, sin acceso al Centro de Aprobaciones (que es solo ADMIN). Cada usuario
ve unicamente las solicitudes que el mismo envio; nunca las de otros ni puede decidir sobre ellas.
"""

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.approvals.models import SolicitudAprobacion
from apps.perfil.models import Perfil

LIMITE = 50


class MiSolicitudSerializer(serializers.ModelSerializer):
    tipo_documento_display = serializers.CharField(source="get_tipo_documento_display")
    estado_display = serializers.CharField(source="get_estado_display")
    numero = serializers.SerializerMethodField()
    valor = serializers.SerializerMethodField()
    aprobador_nombre = serializers.SerializerMethodField()

    def get_numero(self, obj) -> str:
        return str((obj.snapshot_financiero or {}).get("numero", ""))

    def get_valor(self, obj) -> str:
        return str((obj.snapshot_financiero or {}).get("valor", ""))

    def get_aprobador_nombre(self, obj) -> str:
        return str(obj.aprobador) if obj.aprobador_id else ""

    class Meta:
        model = SolicitudAprobacion
        fields = (
            "uuid",
            "tipo_documento",
            "tipo_documento_display",
            "estado",
            "estado_display",
            "numero",
            "valor",
            "fecha_envio",
            "fecha_decision",
            "aprobador_nombre",
            "comentario_devolucion",
        )
        read_only_fields = fields


class MisSolicitudesView(APIView):
    """GET /api/v1/dashboard/mis-solicitudes/ -- las ultimas solicitudes del propio usuario."""

    permission_classes = [IsAuthenticated]

    @extend_schema(responses=MiSolicitudSerializer(many=True))
    def get(self, request):
        perfil = Perfil.objects.filter(user=request.user).first()
        if perfil is None:
            return Response([])
        qs = (
            SolicitudAprobacion.objects.filter(solicitante=perfil)
            .select_related("aprobador", "aprobador__user")
            .order_by("-fecha_envio")[:LIMITE]
        )
        return Response(MiSolicitudSerializer(qs, many=True).data)
