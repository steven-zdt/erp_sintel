"""
SolicitudAprobacionViewSet -- Fase 7 de PLAN_CENTRO_APROBACIONES_DASHBOARD_
COMPRAS.md (#31): API del Centro de Aprobaciones. Montado en
`/api/v1/dashboard/aprobaciones/` (config/api_urls.py) -- el codigo vive en
`apps/approvals/` (dueno real del dominio, #37 del plan: "Dashboard =
presentacion/control", nunca dueno de Approvals/Compras/Requisiciones).

Solo lectura + acciones de workflow -- SolicitudAprobacion nunca se crea/
edita/borra directo via API (se crea como side-effect del BusinessService
del dominio que la necesita: OC, Cotizacion, Nomina, Proyecto).
"""

import logging

from django.core.exceptions import ObjectDoesNotExist
from django.core.exceptions import ValidationError as DjangoValidationError
from django.http import Http404
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied as DRFPermissionDenied
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.approvals.models import SolicitudAprobacion
from apps.approvals.services import SolicitudAprobacionServiceMixin
from apps.approvals.services.selectors import SolicitudAprobacionSelector
from apps.core.api.base import BaseModelViewSet
from apps.core.api.mixins import ServiceErrorMixin
from apps.core.api.permissions import IsAdminRole
from apps.core.datatable import ColumnFilter, ColumnFilterType, DataTableServer, DataTableSpec

from .serializers import (
    AprobarSolicitudInputSerializer,
    DevolverCorreccionInputSerializer,
    SolicitudAprobacionDetailSerializer,
    SolicitudAprobacionListSerializer,
)

logger = logging.getLogger(__name__)

# Errores que los servicios lanzan a proposito; el resto sube al manejador global.
ERRORES_DE_SERVICIO = (
    DRFValidationError,
    DjangoValidationError,
    DRFPermissionDenied,
    ObjectDoesNotExist,
    Http404,
    ValueError,
)


class SolicitudAprobacionViewSet(
    SolicitudAprobacionServiceMixin, ServiceErrorMixin, BaseModelViewSet
):
    """
    ViewSet del Centro de Aprobaciones. Solo ADMIN (#29 del plan: "Solo
    ADMIN debe poder acceder inicialmente al Centro de Aprobaciones").
    """

    queryset = SolicitudAprobacion.objects.none()
    serializer_class = SolicitudAprobacionDetailSerializer
    http_method_names = ["get", "post", "head", "options"]
    permission_classes = [IsAuthenticated, IsAdminRole]

    def get_queryset(self):
        if not hasattr(self, "action") or self.action is None:
            return SolicitudAprobacion.objects.none()
        if self.action in ("list", "dt"):
            return self.get_qs_list()
        uuid_val = self.kwargs.get(self.lookup_url_kwarg or self.lookup_field)
        return self.get_qs_detail(uuid_val)

    def get_serializer_class(self):
        if self.action == "list":
            return SolicitudAprobacionListSerializer
        return SolicitudAprobacionDetailSerializer

    def create(self, request, *args, **kwargs):
        return Response(
            {
                "error": "creacion_no_soportada",
                "message": "Las Solicitudes de Aprobacion se crean automaticamente, nunca directo via API.",
            },
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    @action(detail=False, methods=["get"], url_path="resumen")
    def resumen(self, request):
        """Fase 8 del plan (#6 banner, #7 KPIs): unica fuente de los numeros
        del banner/KPIs del Centro de Aprobaciones -- nunca calculados en JS."""
        try:
            data = SolicitudAprobacionSelector.get_resumen()
            return Response(data, status=status.HTTP_200_OK)
        except ERRORES_DE_SERVICIO as e:
            return self.handle_service_error(e)

    @action(detail=False, methods=["post"], url_path="dt")
    def dt(self, request):
        """Bandeja server-side (Fase 8, #7 del plan) -- DataTables 3.x,
        mismo patron que RequisicionCompraViewSet.dt(). Por defecto solo
        PENDIENTE (la vista de trabajo real del Centro); `?estado=` en el
        payload de columna 4 permite ver otros estados."""
        # Columnas (Fase 8, #7 del plan): 0 Prioridad, 1 Tipo, 2 Documento,
        # 3 Solicitante, 4 Proyecto, 5 Origen(Cotizacion), 6 Valor, 7 Riesgo,
        # 8 Tiempo pendiente, 9 Estado, 10 Accion.
        base_qs = self.get_qs_list()
        spec = DataTableSpec(
            fields_map={
                0: "prioridad",
                8: "fecha_envio",
                9: "estado",
            },
            search_fields=[
                "snapshot_financiero__numero",
                "snapshot_financiero__cotizacion_numero",
                "snapshot_financiero__proyecto_nombre",
            ],
            base_qs=base_qs,
            serializer=SolicitudAprobacionListSerializer,
            column_filters={
                0: ColumnFilter("prioridad", ColumnFilterType.EXACT),
                1: ColumnFilter("tipo_documento", ColumnFilterType.EXACT),
                9: ColumnFilter("estado", ColumnFilterType.EXACT),
            },
        )
        return DataTableServer(spec).handle(request)

    @action(detail=True, methods=["get"], url_path="trazabilidad")
    def trazabilidad(self, request, uuid=None):
        try:
            solicitud = self.get_object()
            dto = self.service_trazabilidad(solicitud)
            return Response(dto, status=status.HTTP_200_OK)
        except ERRORES_DE_SERVICIO as e:
            return self.handle_service_error(e)

    @extend_schema(request=AprobarSolicitudInputSerializer)
    @action(detail=True, methods=["post"], url_path="aprobar")
    def aprobar(self, request, uuid=None):
        try:
            entrada = AprobarSolicitudInputSerializer(data=request.data)
            entrada.is_valid(raise_exception=True)
            observacion = entrada.validated_data["observacion"]
            success, result, status_code = self.service_aprobar(uuid, observacion)
            if not success:
                return Response(result, status=status_code)
            out_serializer = SolicitudAprobacionDetailSerializer(result)
            return Response(out_serializer.data, status=status.HTTP_200_OK)
        except ERRORES_DE_SERVICIO as e:
            return self.handle_service_error(e)

    @extend_schema(request=DevolverCorreccionInputSerializer)
    @action(detail=True, methods=["post"], url_path="devolver-correccion")
    def devolver_correccion(self, request, uuid=None):
        """LOOP 2/21 del plan (PLAN_MARCO_APROBACIONES_EMPRESARIAL_SINTEL_
        LOOP.md): reemplaza el antiguo endpoint `rechazar/` -- "rechazar"
        definitivo queda fuera de V1 (#5 del plan)."""
        try:
            entrada = DevolverCorreccionInputSerializer(data=request.data)
            entrada.is_valid(raise_exception=True)
            comentario = entrada.validated_data.get("comentario", "")
            if not comentario:
                return Response(
                    {
                        "error": "comentario_requerido",
                        "message": "Debe indicar un comentario para devolver la solicitud a corrección.",
                    },
                    status=status.HTTP_422_UNPROCESSABLE_ENTITY,
                )
            success, result, status_code = self.service_devolver_para_correccion(uuid, comentario)
            if not success:
                return Response(result, status=status_code)
            out_serializer = SolicitudAprobacionDetailSerializer(result)
            return Response(out_serializer.data, status=status.HTTP_200_OK)
        except ERRORES_DE_SERVICIO as e:
            return self.handle_service_error(e)
