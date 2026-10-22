"""
GastoImportMixin -- endpoints de "Importar/Exportar Gastos" (Excel/CSV).

Mismo mirror que `apps/empleados/api/import_mixin.py` /
`apps/proveedores/api/import_mixin.py`. El lookahead negativo de
`import_detail` incluye "plantilla" desde el principio.
"""

import logging
import re

from django.conf import settings
from django.http import HttpResponse
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.request import Request
from rest_framework.response import Response

from apps.core.api.pagination import StandardResultsSetPagination
from apps.gastos.api.serializers import GastoImportBatchSerializer, GastoImportRowSerializer
from apps.gastos.services.export_service import GastoExportService
from apps.gastos.services.import_batch_business_service import (
    GastoImportBusinessService,
    GastoImportError,
)
from apps.gastos.services.import_batch_selectors import GastoImportSelectors
from apps.gastos.services.import_parser import GastoImportParsingError
from apps.gastos.services.import_template_service import GastoImportTemplateService
from apps.perfil.services.crud_service import PerfilCRUDService

log_up = logging.getLogger("gastos")

_ALLOWED_EXTENSIONS = (".csv", ".xls", ".xlsx")


def _sanitize_filename(name: str) -> str:
    name = (name or "gastos").replace("\\", "/").rsplit("/", 1)[-1]
    name = re.sub(r"[^A-Za-z0-9._ -]", "_", name)
    return name[:255] or "gastos"


class GastoImportMixin:
    """Mixin especializado para "Importar/Exportar Gastos" en GastoViewSet."""

    @action(
        detail=False,
        methods=["post"],
        url_path="import/preview",
        parser_classes=[MultiPartParser, FormParser],
    )
    def import_preview(self, request: Request) -> Response:
        """POST /api/v1/gastos/import/preview/ -- sube y parsea, crea staging (sin crear Documento Soporte)."""
        file = request.FILES.get("file")
        if not file:
            return Response(
                {
                    "error": "missing_file",
                    "message": "Debe seleccionar un archivo antes de continuar.",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        filename = _sanitize_filename(file.name)
        if not filename.lower().endswith(_ALLOWED_EXTENSIONS):
            return Response(
                {
                    "error": "unsupported_extension",
                    "message": f"Tipo de archivo no soportado. Use uno de estos formatos: {', '.join(_ALLOWED_EXTENSIONS)}.",
                },
                status=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            )

        max_size_mb = getattr(settings, "GASTO_IMPORT_MAX_SIZE_MB", 10)
        if file.size > max_size_mb * 1024 * 1024:
            return Response(
                {
                    "error": "file_too_large",
                    "message": f"El archivo supera el limite de {max_size_mb} MB.",
                },
                status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            )

        try:
            content = file.read()
        except Exception:
            return Response(
                {"error": "read_error", "message": "Error al leer el archivo."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        created_by = PerfilCRUDService.perfil_de(request.user)

        try:
            batch, reused = GastoImportBusinessService.preview_batch(
                filename=filename, content=content, created_by=created_by
            )
        except GastoImportParsingError as exc:
            log_up.warning("gasto_import_preview_failed", extra={"error": str(exc)[:300]})
            return Response(
                {"error": "parse_error", "message": str(exc)},
                status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            )
        except Exception:
            log_up.exception("gasto_import_preview_unexpected_error")
            return Response(
                {
                    "error": "parse_error",
                    "message": "No se pudo procesar el archivo. Verifique que el formato sea correcto e intente de nuevo.",
                },
                status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            )

        log_up.info(
            "gasto_import_preview_ok",
            extra={"batch_uuid": str(batch.uuid), "reused": reused},
        )
        data = GastoImportBatchSerializer(batch).data
        data["reused"] = reused
        return Response(data, status=status.HTTP_200_OK)

    @action(detail=False, methods=["post"], url_path="import/validate", parser_classes=[JSONParser])
    def import_validate(self, request: Request) -> Response:
        """POST /api/v1/gastos/import/validate/ -- Body: {"batch_uuid": "<uuid>"}."""
        return self._import_transition(request, sync_fn_name="validate_batch")

    @action(detail=False, methods=["post"], url_path="import/commit", parser_classes=[JSONParser])
    def import_commit(self, request: Request) -> Response:
        """POST /api/v1/gastos/import/commit/ -- unico paso que crea Documentos Soporte reales."""
        return self._import_transition(request, sync_fn_name="commit_batch")

    def _import_transition(self, request: Request, *, sync_fn_name: str) -> Response:
        batch_uuid = request.data.get("batch_uuid")
        if not batch_uuid:
            return Response(
                {"error": "missing_batch_uuid", "message": "Falta 'batch_uuid'."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        batch = GastoImportSelectors.get_batch(batch_uuid)
        if not batch:
            return Response(
                {"error": "not_found", "message": "Lote de importación no encontrado."},
                status=status.HTTP_404_NOT_FOUND,
            )

        sync_fn = getattr(GastoImportBusinessService, sync_fn_name)
        try:
            batch = sync_fn(batch)
        except GastoImportError as exc:
            return Response(
                {"error": "invalid_state", "message": str(exc)},
                status=status.HTTP_409_CONFLICT,
            )
        except Exception:
            log_up.exception("gasto_import_transition_error", extra={"batch_uuid": str(batch_uuid)})
            return Response(
                {
                    "error": "internal",
                    "message": "Ocurrió un error inesperado al procesar el lote. Intente de nuevo o contacte soporte.",
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        log_up.info(
            "gasto_import_transition_ok",
            extra={"batch_uuid": str(batch.uuid), "status": batch.status},
        )
        return Response(GastoImportBatchSerializer(batch).data, status=status.HTTP_200_OK)

    # WARNING: el lookahead negativo en batch_uuid es OBLIGATORIO -- debe
    # excluir TODAS las rutas literales bajo import/ (incluyendo
    # "plantilla", bug real ya encontrado y corregido en el equivalente de
    # Empleados).
    @action(
        detail=False,
        methods=["get"],
        url_path=r"import/(?P<batch_uuid>(?!(?:preview|validate|commit|plantilla)(?:/|$))[^/]+)",
    )
    def import_detail(self, request: Request, batch_uuid: str = None) -> Response:
        """GET /api/v1/gastos/import/{batch_uuid}/ -- estado + progreso del lote."""
        batch = GastoImportSelectors.get_batch(batch_uuid)
        if not batch:
            return Response(
                {"error": "not_found", "message": "Lote de importación no encontrado."},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(GastoImportBatchSerializer(batch).data, status=status.HTTP_200_OK)

    @action(
        detail=False,
        methods=["get"],
        url_path=r"import/(?P<batch_uuid>(?!preview$|validate$|commit$|plantilla$)[^/]+)/rows",
    )
    def import_rows(self, request: Request, batch_uuid: str = None) -> Response:
        """GET /api/v1/gastos/import/{batch_uuid}/rows/ -- ?status=VALID|INVALID|..."""
        batch = GastoImportSelectors.get_batch(batch_uuid)
        if not batch:
            return Response(
                {"error": "not_found", "message": "Lote de importación no encontrado."},
                status=status.HTTP_404_NOT_FOUND,
            )

        status_filter = request.query_params.get("status")
        qs = GastoImportSelectors.qs_rows(batch_uuid, status=status_filter)

        paginator = StandardResultsSetPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        serializer = GastoImportRowSerializer(page, many=True)
        return paginator.get_paginated_response(serializer.data)

    @action(detail=False, methods=["get"], url_path="import/plantilla")
    def import_plantilla(self, request: Request) -> Response:
        """GET /api/v1/gastos/import/plantilla/ -- descarga la plantilla .xlsx."""
        contenido = GastoImportTemplateService.generar_xlsx()
        response = HttpResponse(
            contenido,
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        response["Content-Disposition"] = 'attachment; filename="plantilla_gastos.xlsx"'
        return response

    @action(detail=False, methods=["get"], url_path="exportar")
    def exportar(self, request: Request) -> Response:
        """GET /api/v1/gastos/exportar/ -- exporta el listado completo a CSV."""
        contenido = GastoExportService.generar_csv()
        response = HttpResponse(contenido, content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = 'attachment; filename="gastos.csv"'
        return response
