"""API del estado de cuenta ante la DIAN copiado de MUISCA (2026-11-21).

Montada en /api/v1/empresas/obligaciones-muisca/:

  GET  /                 obligaciones vigentes (ADMIN/OPERADOR)
  GET  /estado-cuenta/   agrupadas por estado (deuda vencida, al dia, con excedente, saldo a favor) + avisos
  POST /sincronizar/     carga una lectura completa de «Consulta Obligacion Financiera» (ADMIN)

El ERP no se conecta al portal: la lectura la hace una persona (o Claude con la extension de Chrome) y se carga aqui.
"""

from __future__ import annotations

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.decorators import action
from rest_framework.request import Request
from rest_framework.response import Response

from apps.core.api.base import BaseModelViewSet
from apps.core.api.mixins import ServiceErrorMixin
from apps.core.api.permissions import IsAdminRole, IsOperadorOrAdmin
from apps.empresa.models import ObligacionDian
from apps.empresa.services.obligaciones_muisca import ObligacionesDianService


class ObligacionDianSerializer(serializers.ModelSerializer):
    class Meta:
        model = ObligacionDian
        fields = (
            "uuid",
            "obligacion",
            "impuesto",
            "anio",
            "periodo",
            "estado_saldo",
            "valor",
            "vigente",
            "consultado_en",
            "fuente",
        )
        read_only_fields = fields


class FilaObligacionSerializer(serializers.Serializer):
    obligacion = serializers.CharField(max_length=30)
    impuesto = serializers.CharField(max_length=150)
    anio = serializers.IntegerField(min_value=1990, max_value=2100)
    periodo = serializers.IntegerField(min_value=1, max_value=13)
    estado_saldo = serializers.ChoiceField(choices=ObligacionDian.EstadoSaldo.choices)
    valor = serializers.CharField(max_length=30, help_text="Formato de MUISCA (6.420.000) o entero")


class SincronizarObligacionesSerializer(serializers.Serializer):
    consultado_en = serializers.DateTimeField()
    fuente = serializers.CharField(max_length=250)
    nota = serializers.CharField(required=False, allow_blank=True, default="")
    filas = FilaObligacionSerializer(many=True)


class ObligacionDianViewSet(ServiceErrorMixin, BaseModelViewSet):
    serializer_class = ObligacionDianSerializer
    queryset = ObligacionDian.objects.filter(vigente=True)
    http_method_names = ["get", "post", "head", "options"]

    def get_permissions(self):
        if self.action == "sincronizar":
            return [IsAdminRole()]
        return [IsOperadorOrAdmin()]

    def get_queryset(self):
        return ObligacionDian.objects.filter(vigente=True).order_by("-anio", "-periodo")

    @extend_schema(exclude=True)
    def create(self, request, *args, **kwargs):  # solo por /sincronizar/
        return Response(
            {"detail": "Use /sincronizar/ con la lectura completa de MUISCA."},
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    @action(detail=False, methods=["get"], url_path="estado-cuenta")
    def estado_cuenta(self, request: Request) -> Response:
        return Response(ObligacionesDianService.estado_de_cuenta())

    @extend_schema(request=SincronizarObligacionesSerializer, responses={201: OpenApiTypes.OBJECT})
    @action(detail=False, methods=["post"], url_path="sincronizar")
    def sincronizar(self, request: Request) -> Response:
        entrada = SincronizarObligacionesSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        datos = entrada.validated_data
        from apps.perfil.services.crud_service import (
            PerfilCRUDService,  # diferido: evita el ciclo empresa<->perfil
        )

        sinc = ObligacionesDianService.sincronizar(
            [dict(f) for f in datos["filas"]],
            consultado_en=datos["consultado_en"],
            fuente=datos["fuente"],
            nota=datos.get("nota", ""),
            perfil=PerfilCRUDService.perfil_de(request.user),
        )
        return Response(
            {"uuid": str(sinc.uuid), "resumen": sinc.resumen}, status=status.HTTP_201_CREATED
        )
