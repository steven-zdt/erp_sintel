"""
ProveedorImportMixin -- endpoints de "Importar/Exportar Proveedores" (Excel/CSV).

Mismo mirror que `apps/empleados/api/import_mixin.py`. El lookahead
negativo de `import_detail` incluye "plantilla" DESDE EL PRINCIPIO -- bug
real encontrado en Empleados (se le olvido ahi la primera vez, corregido
solo despues de que un test de contrato HTTP lo detectara). No se repite
aqui.
"""

import logging
import re

from django.conf import settings
from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.request import Request
from rest_framework.response import Response

from apps.core.api.pagination import StandardResultsSetPagination
from apps.perfil.services.crud_service import PerfilCRUDService
from apps.proveedores.api.serializers import (
    ProveedorImportBatchSerializer,
    ProveedorImportRowSerializer,
)
from apps.proveedores.services import clasificacion_suministro_service as clasificacion
from apps.proveedores.services.export_service import ProveedorExportService
from apps.proveedores.services.import_batch_business_service import (
    ProveedorImportBusinessService,
    ProveedorImportError,
)
from apps.proveedores.services.import_batch_selectors import ProveedorImportSelectors
from apps.proveedores.services.import_parser import ProveedorImportParsingError
from apps.proveedores.services.import_template_service import ProveedorImportTemplateService

log_up = logging.getLogger("proveedores")

_ALLOWED_EXTENSIONS = (".csv", ".xls", ".xlsx")


def _sanitize_filename(name: str) -> str:
    name = (name or "proveedores").replace("\\", "/").rsplit("/", 1)[-1]
    name = re.sub(r"[^A-Za-z0-9._ -]", "_", name)
    return name[:255] or "proveedores"


class ClasificacionSuministroSerializer(serializers.Serializer):
    file = serializers.FileField(help_text="CSV descargado de este mismo recurso, con las marcas.")
    aplicar = serializers.BooleanField(default=False, help_text="Sin esto solo es vista previa.")


class ProveedorImportMixin:
    """Mixin especializado para "Importar/Exportar Proveedores" en ProveedorViewSet."""

    @action(
        detail=False,
        methods=["post"],
        url_path="import/preview",
        parser_classes=[MultiPartParser, FormParser],
    )
    def import_preview(self, request: Request) -> Response:
        """POST /api/v1/proveedores/import/preview/ -- sube y parsea, crea staging (sin crear Proveedor)."""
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

        max_size_mb = getattr(settings, "PROVEEDOR_IMPORT_MAX_SIZE_MB", 10)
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
            batch, reused = ProveedorImportBusinessService.preview_batch(
                filename=filename, content=content, created_by=created_by
            )
        except ProveedorImportParsingError as exc:
            log_up.warning("proveedor_import_preview_failed", extra={"error": str(exc)[:300]})
            return Response(
                {"error": "parse_error", "message": str(exc)},
                status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            )
        except Exception:
            log_up.exception("proveedor_import_preview_unexpected_error")
            return Response(
                {
                    "error": "parse_error",
                    "message": "No se pudo procesar el archivo. Verifique que el formato sea correcto e intente de nuevo.",
                },
                status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            )

        log_up.info(
            "proveedor_import_preview_ok",
            extra={"batch_uuid": str(batch.uuid), "reused": reused},
        )
        data = ProveedorImportBatchSerializer(batch).data
        data["reused"] = reused
        return Response(data, status=status.HTTP_200_OK)

    @action(detail=False, methods=["post"], url_path="import/validate", parser_classes=[JSONParser])
    def import_validate(self, request: Request) -> Response:
        """POST /api/v1/proveedores/import/validate/ -- Body: {"batch_uuid": "<uuid>"}."""
        return self._import_transition(request, sync_fn_name="validate_batch")

    @action(detail=False, methods=["post"], url_path="import/commit", parser_classes=[JSONParser])
    def import_commit(self, request: Request) -> Response:
        """POST /api/v1/proveedores/import/commit/ -- unico paso que crea Proveedores reales."""
        return self._import_transition(request, sync_fn_name="commit_batch")

    def _import_transition(self, request: Request, *, sync_fn_name: str) -> Response:
        batch_uuid = request.data.get("batch_uuid")
        if not batch_uuid:
            return Response(
                {"error": "missing_batch_uuid", "message": "Falta 'batch_uuid'."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        batch = ProveedorImportSelectors.get_batch(batch_uuid)
        if not batch:
            return Response(
                {"error": "not_found", "message": "Lote de importación no encontrado."},
                status=status.HTTP_404_NOT_FOUND,
            )

        sync_fn = getattr(ProveedorImportBusinessService, sync_fn_name)
        try:
            batch = sync_fn(batch)
        except ProveedorImportError as exc:
            return Response(
                {"error": "invalid_state", "message": str(exc)},
                status=status.HTTP_409_CONFLICT,
            )
        except Exception:
            log_up.exception(
                "proveedor_import_transition_error", extra={"batch_uuid": str(batch_uuid)}
            )
            return Response(
                {
                    "error": "internal",
                    "message": "Ocurrió un error inesperado al procesar el lote. Intente de nuevo o contacte soporte.",
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        log_up.info(
            "proveedor_import_transition_ok",
            extra={"batch_uuid": str(batch.uuid), "status": batch.status},
        )
        return Response(ProveedorImportBatchSerializer(batch).data, status=status.HTTP_200_OK)

    # WARNING: el lookahead negativo en batch_uuid es OBLIGATORIO -- debe
    # excluir TODAS las rutas literales bajo import/ (preview/validate/
    # commit/plantilla), sin el, este patron generico captura literalmente
    # esas palabras como si fueran un batch_uuid (bug real ya encontrado y
    # corregido en el equivalente de Empleados -- aqui se incluye
    # "plantilla" desde el principio para no repetirlo).
    @action(
        detail=False,
        methods=["get"],
        url_path=r"import/(?P<batch_uuid>(?!(?:preview|validate|commit|plantilla)(?:/|$))[^/]+)",
    )
    def import_detail(self, request: Request, batch_uuid: str = None) -> Response:
        """GET /api/v1/proveedores/import/{batch_uuid}/ -- estado + progreso del lote."""
        batch = ProveedorImportSelectors.get_batch(batch_uuid)
        if not batch:
            return Response(
                {"error": "not_found", "message": "Lote de importación no encontrado."},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(ProveedorImportBatchSerializer(batch).data, status=status.HTTP_200_OK)

    @action(
        detail=False,
        methods=["get"],
        url_path=r"import/(?P<batch_uuid>(?!preview$|validate$|commit$|plantilla$)[^/]+)/rows",
    )
    def import_rows(self, request: Request, batch_uuid: str = None) -> Response:
        """GET /api/v1/proveedores/import/{batch_uuid}/rows/ -- ?status=VALID|INVALID|..."""
        batch = ProveedorImportSelectors.get_batch(batch_uuid)
        if not batch:
            return Response(
                {"error": "not_found", "message": "Lote de importación no encontrado."},
                status=status.HTTP_404_NOT_FOUND,
            )

        status_filter = request.query_params.get("status")
        qs = ProveedorImportSelectors.qs_rows(batch_uuid, status=status_filter)

        paginator = StandardResultsSetPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        serializer = ProveedorImportRowSerializer(page, many=True)
        return paginator.get_paginated_response(serializer.data)

    @action(detail=False, methods=["get"], url_path="import/plantilla")
    def import_plantilla(self, request: Request) -> Response:
        """GET /api/v1/proveedores/import/plantilla/ -- descarga la plantilla .xlsx."""
        contenido = ProveedorImportTemplateService.generar_xlsx()
        response = HttpResponse(
            contenido,
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        response["Content-Disposition"] = 'attachment; filename="plantilla_proveedores.xlsx"'
        return response

    @action(detail=False, methods=["get"], url_path="exportar")
    def exportar(self, request: Request) -> Response:
        """GET /api/v1/proveedores/exportar/ -- exporta el listado completo a CSV."""
        contenido = ProveedorExportService.generar_csv()
        response = HttpResponse(contenido, content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = 'attachment; filename="proveedores.csv"'
        return response

    @extend_schema(methods=["GET"], responses={(200, "text/csv"): OpenApiTypes.STR})
    @extend_schema(
        methods=["POST"],
        request={"multipart/form-data": ClasificacionSuministroSerializer},
        responses={200: OpenApiTypes.OBJECT},
    )
    @action(
        detail=False,
        methods=["get", "post"],
        url_path="clasificacion-suministro",
        parser_classes=[MultiPartParser, FormParser],
    )
    def clasificacion_suministro(self, request: Request) -> Response:
        """GET: CSV para marcar que suministra cada proveedor. POST: vista previa o aplicacion."""
        if request.method == "GET":
            response = HttpResponse(
                clasificacion.generar_csv(), content_type="text/csv; charset=utf-8"
            )
            response["Content-Disposition"] = 'attachment; filename="clasificacion_proveedores.csv"'
            return response
        entrada = ClasificacionSuministroSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        archivo = entrada.validated_data["file"]
        max_size_mb = getattr(settings, "PROVEEDOR_IMPORT_MAX_SIZE_MB", 10)
        if not archivo.name.lower().endswith(".csv") or archivo.size > max_size_mb * 1024 * 1024:
            raise serializers.ValidationError({"file": f"Suba un CSV de máximo {max_size_mb} MB."})
        return Response(clasificacion.procesar(archivo.read(), entrada.validated_data["aplicar"]))
