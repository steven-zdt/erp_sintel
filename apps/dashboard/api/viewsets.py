"""
ViewSet para Dashboard v3.9.4 — Endpoints de métricas consolidadas.

- GET  /api/v1/dashboard/                 metricas consolidadas
- GET  /api/v1/dashboard/metricas/        alias
- POST /api/v1/dashboard/invalidar-cache/ invalida cache (ADMIN)
- GET  /api/v1/dashboard/kpis-por-sede/   KPIs por sede (?fecha_inicio=&fecha_fin=)

El Centro de Aprobaciones vive en /api/v1/dashboard/aprobaciones/ (apps.approvals).
"""

import logging

from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.core.api.mixins import ServiceErrorMixin
from apps.core.api.permissions import IsAdminRole, get_rol
from apps.dashboard.api.serializers import (
    DashboardMetricasSerializer,
    KpiSedeParamsSerializer,
    KpiSedeSerializer,
)
from apps.dashboard.services import DashboardServiceMixin

logger = logging.getLogger(__name__)


class DashboardViewSet(DashboardServiceMixin, ServiceErrorMixin, viewsets.ViewSet):
    """Dashboard Ejecutivo (sin modelo propio expuesto: todo sale del Service Layer)."""

    permission_classes = [IsAuthenticated]
    serializer_class = DashboardMetricasSerializer

    def list(self, request, *args, **kwargs):
        try:
            metricas = self.service_obtener_metricas()
            data = DashboardMetricasSerializer(metricas).data
            # Periodo historico: el pago de sus facturas no se gestiona (no va en la cache,
            # que se comparte por periodo, pero se calcula barato por peticion).
            from apps.core.ejercicios import pagos_no_gestionados_activo

            data["periodo_historico"] = pagos_no_gestionados_activo()
            # El total de nomina agrega salarios: VISOR no lo recibe (la cache es global).
            if get_rol(request.user) not in ("ADMIN", "OPERADOR") and data.get("empleados"):
                data["empleados"]["total_nómina_mes"] = None
            return Response(data, status=status.HTTP_200_OK)
        except Exception as e:
            return self.handle_service_error(e)

    @action(detail=False, methods=["get"])
    def metricas(self, request):
        return self.list(request)

    @action(
        detail=False,
        methods=["post"],
        url_path="invalidar-cache",
        permission_classes=[IsAuthenticated, IsAdminRole],
    )
    def invalidar_cache(self, request):
        self.service_invalidar_cache()
        return Response({"detail": "Cache invalidado correctamente"}, status=status.HTTP_200_OK)

    @action(
        detail=False, methods=["get"], url_path="kpis-por-sede", serializer_class=KpiSedeSerializer
    )
    def kpis_por_sede(self, request):
        try:
            # Los filtros vacios (`?fecha_inicio=`) equivalen a no enviarlos.
            params = KpiSedeParamsSerializer(
                data={
                    k: v
                    for k in ("fecha_inicio", "fecha_fin")
                    if (v := request.query_params.get(k))
                }
            )
            params.is_valid(raise_exception=True)
            rows = self.service_kpis_por_sede(
                fecha_inicio=params.validated_data.get("fecha_inicio"),
                fecha_fin=params.validated_data.get("fecha_fin"),
            )
            return Response(KpiSedeSerializer(rows, many=True).data, status=status.HTTP_200_OK)
        except Exception as e:
            return self.handle_service_error(e)
