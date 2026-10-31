"""
ViewSet del Reporting Hub -- FASE 27 (mision Reporting Hub).

No hereda BaseModelViewSet (ModelViewSet con lookup UUID) porque no expone
CRUD de un modelo Django -- expone un catalogo declarativo + ejecucion de
consultas, el mismo patron ya aceptado en esta app para
LibroDiarioViewSet (apps/contabilidad/api/viewsets.py). Reutiliza
autenticacion/permisos existentes en vez de inventar nuevos.
"""

import logging

from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import status, viewsets
from rest_framework.authentication import SessionAuthentication
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework_simplejwt.authentication import JWTAuthentication

from apps.core.api.permissions import IsOperadorOrAdmin
from services.reporting.api.serializers import (
    ReportExportRequestSerializer,
    ReportQueryRequestSerializer,
)
from services.reporting.contracts import ReportRequest
from services.reporting.exporters import export
from services.reporting.query_engine import ReportQueryEngine, ReportValidationError
from services.reporting.registry import registry
from services.reporting.scope import ScopeViolationError

logger = logging.getLogger("services.reporting.api")

_CONTENT_TYPES = {
    "csv": "text/csv",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


def _parse_export_query_params(query_params) -> dict:
    """Traduce ?filters[fecha_inicio]=X&group_by=a,b&export_format=csv (GET,
    para que un <a href> normal dispare la descarga sin JS) al mismo shape
    que ReportExportRequestSerializer espera desde JSON (POST).

    WARNING: el parametro se llama `export_format`, NO `format` -- ver nota
    en ReportExportRequestSerializer (colision con URL_FORMAT_OVERRIDE de DRF)."""
    filters = {}
    prefix = "filters["
    for key in query_params:
        if key.startswith(prefix) and key.endswith("]"):
            filters[key[len(prefix) : -1]] = query_params[key]

    data = {"filters": filters}
    if query_params.get("dataset_id"):
        data["dataset_id"] = query_params["dataset_id"]
    if query_params.get("group_by"):
        data["group_by"] = [v for v in query_params["group_by"].split(",") if v]
    if query_params.get("measures"):
        data["measures"] = [v for v in query_params["measures"].split(",") if v]
    if query_params.get("order_by"):
        data["order_by"] = query_params["order_by"]
    if query_params.get("page"):
        data["page"] = query_params["page"]
    if query_params.get("page_size"):
        data["page_size"] = query_params["page_size"]
    if query_params.get("export_format"):
        data["export_format"] = query_params["export_format"]
    return data


def _dataset_to_dict(dataset) -> dict:
    return {
        "dataset_id": dataset.dataset_id,
        "owner_app": dataset.owner_app,
        "name": dataset.name,
        "description": dataset.description,
        "dimensions": [
            {
                "name": d.name,
                "label": d.label,
                "type": d.field_type.value,
                "description": d.description,
            }
            for d in dataset.dimensions
        ],
        "measures": [
            {
                "name": m.name,
                "label": m.label,
                "type": m.field_type.value,
                "aggregation": m.aggregation.value,
                "description": m.description,
            }
            for m in dataset.measures
        ],
        "filters": [
            {
                "name": f.name,
                "label": f.label,
                "type": f.field_type.value,
                "description": f.description,
                "required": f.required,
            }
            for f in dataset.filters
        ],
        "default_ordering": dataset.default_ordering,
        "export_formats": list(dataset.export_formats),
    }


class ReportingViewSet(viewsets.ViewSet):
    """
    GET  /api/v1/reporting/                    -> catalogo completo
    GET  /api/v1/reporting/{dataset_id}/       -> contrato de un dataset
    POST /api/v1/reporting/query/              -> ejecuta un ReportRequest, JSON
    POST /api/v1/reporting/export/             -> ejecuta y exporta (csv/xlsx)

    El alcance se resuelve dentro de ReportQueryEngine.execute() via el
    Scope Engine (services/reporting/scope.py), no en la capa HTTP.

    Hallazgo S4 (memoria.md, auditoria de services): VISOR no accede a ningun dataset -- decision
    del usuario (2026-10-30), mismo criterio que DIAN ("son cifras contables"). ADMIN/OPERADOR
    tienen acceso completo (el Reporting Hub es de solo lectura por naturaleza: `query`/`export`
    nunca escriben, no hay distincion de permisos entre ambos roles).
    """

    authentication_classes = [JWTAuthentication, SessionAuthentication]
    permission_classes = [IsOperadorOrAdmin]
    # WARNING: BUGFIX: el regex por defecto de DRF para `pk` ([^/.]+) excluye
    # el punto -- dataset_id usa notacion "app.dataset" (ej. "ventas.resumen"),
    # por lo que GET /reporting/<dataset_id>/ nunca resolvia. Confirmado en
    # vivo: retornaba 404 "No encontrado" para todo dataset_id con punto.
    lookup_value_regex = r"[^/]+"

    @extend_schema(responses={200: OpenApiTypes.OBJECT}, operation_id="reporting_catalogo")
    def list(self, request, *args, **kwargs):
        datasets = registry.list_datasets()
        return Response([_dataset_to_dict(d) for d in datasets])

    @extend_schema(responses={200: OpenApiTypes.OBJECT}, operation_id="reporting_dataset")
    def retrieve(self, request, pk=None, *args, **kwargs):
        dataset = registry.get_dataset(pk)
        if dataset is None:
            return Response(
                {"detail": f"Dataset desconocido: {pk}"}, status=status.HTTP_404_NOT_FOUND
            )
        return Response(_dataset_to_dict(dataset))

    @extend_schema(request=ReportQueryRequestSerializer, responses={200: OpenApiTypes.OBJECT})
    @action(detail=False, methods=["post"], url_path="query")
    def query(self, request):
        serializer = ReportQueryRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        report_request = ReportRequest(
            dataset_id=data["dataset_id"],
            filters=data["filters"],
            group_by=tuple(data["group_by"]),
            measures=tuple(data["measures"]),
            order_by=data["order_by"],
            page=data["page"],
            page_size=data["page_size"],
        )
        try:
            result = ReportQueryEngine().execute(report_request, request)
        except ReportValidationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except ScopeViolationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        return Response(result.to_dict())

    @extend_schema(request=ReportExportRequestSerializer, responses={200: OpenApiTypes.BINARY})
    @action(detail=False, methods=["get", "post"], url_path="export")
    def export_report(self, request):
        # GET: descarga directa via <a href> (sin JS, sin CSRF -- solo
        # lectura). POST: cliente JS que ya tenga el ReportRequest armado.
        payload = (
            _parse_export_query_params(request.query_params)
            if request.method == "GET"
            else request.data
        )
        serializer = ReportExportRequestSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        report_request = ReportRequest(
            dataset_id=data["dataset_id"],
            filters=data["filters"],
            group_by=tuple(data["group_by"]),
            measures=tuple(data["measures"]),
            order_by=data["order_by"],
            page=data["page"],
            page_size=data["page_size"],
        )
        fmt = data["export_format"]
        try:
            result = ReportQueryEngine().execute(report_request, request)
        except ReportValidationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except ScopeViolationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)

        if fmt == "json":
            return Response(export(result, fmt))

        try:
            payload = export(result, fmt)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        response = HttpResponse(
            payload, content_type=_CONTENT_TYPES.get(fmt, "application/octet-stream")
        )
        filename = f"{result.dataset_id}.{fmt}"
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response
