"""API de los datos del contador para el borrador del F-2593 (plan DIAN 5.2, 2026-11-20).

Montada en /api/v1/empresas/datos-f2593/:

  GET    /?anio=          datos registrados (ADMIN/OPERADOR)
  POST   /                registra los del bimestre: aportes a pension de la PILA, tarifas ICA por municipio (ADMIN)
  PATCH  /<uuid>/         corrige (ADMIN); DELETE /<uuid>/ los quita (ADMIN)

Son datos que el ERP no puede deducir: el borrador los usa cuando no llegan como parametro y nunca se rellenan solos.
"""

from __future__ import annotations

from decimal import Decimal

from rest_framework import serializers

from apps.core.api.base import BaseModelViewSet
from apps.core.api.eliminacion import EliminacionEnCascadaMixin
from apps.core.api.mixins import ServiceErrorMixin
from apps.core.api.permissions import IsAdminRole, IsOperadorOrAdmin
from apps.empresa.models import DatoContadorF2593, Empresa


class DatoContadorF2593Serializer(serializers.ModelSerializer):
    class Meta:
        model = DatoContadorF2593
        fields = (
            "uuid",
            "anio",
            "periodo",
            "aportes_pension",
            "tarifas_ica",
            "fuente",
            "nota",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("uuid", "created_at", "updated_at")
        validators = []  # la unicidad (empresa, anio, periodo) se valida abajo

    def validate_periodo(self, value):
        if not 1 <= value <= 6:
            raise serializers.ValidationError("El bimestre va de 1 a 6.")
        return value

    def validate_aportes_pension(self, value):
        if value is not None and value < 0:
            raise serializers.ValidationError("No puede ser negativo.")
        return value

    def validate_tarifas_ica(self, value):
        if not isinstance(value, dict):
            raise serializers.ValidationError("Debe ser un objeto {codigo DANE: tarifa por mil}.")
        limpio = {}
        for cod, tarifa in value.items():
            cod = str(cod).strip()
            if not (len(cod) == 5 and cod.isdigit()):
                raise serializers.ValidationError(f"Codigo DANE invalido: {cod} (5 digitos).")
            try:
                t = Decimal(str(tarifa))
            except Exception as exc:
                raise serializers.ValidationError(f"Tarifa invalida para {cod}.") from exc
            if not Decimal("0") <= t <= Decimal("50"):
                raise serializers.ValidationError(f"Tarifa por mil fuera de rango para {cod}.")
            limpio[cod] = str(t)
        return limpio

    def validate(self, attrs):
        anio = attrs.get("anio", getattr(self.instance, "anio", None))
        periodo = attrs.get("periodo", getattr(self.instance, "periodo", None))
        repetido = DatoContadorF2593.objects.filter(anio=anio, periodo=periodo)
        if self.instance:
            repetido = repetido.exclude(pk=self.instance.pk)
        if repetido.exists():
            raise serializers.ValidationError(
                {"periodo": "Ya hay datos del contador para ese bimestre: corrijalos (PATCH)."}
            )
        return attrs


class DatoContadorF2593ViewSet(EliminacionEnCascadaMixin, ServiceErrorMixin, BaseModelViewSet):
    serializer_class = DatoContadorF2593Serializer
    queryset = DatoContadorF2593.objects.all()
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [IsOperadorOrAdmin()]
        return [IsAdminRole()]

    def get_queryset(self):
        qs = DatoContadorF2593.objects.order_by("-anio", "-periodo")
        anio = self.request.query_params.get("anio")
        if anio and anio.isdigit():
            qs = qs.filter(anio=int(anio))
        return qs

    def perform_create(self, serializer):
        serializer.save(empresa=Empresa.objects.first())
