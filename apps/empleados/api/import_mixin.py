"""
EmpleadoImportMixin -- endpoints de "Importar/Exportar Empleados" (Excel/CSV).

PLAN_IMPORTAR_EXPORTAR_EMPLEADOS_EXCEL_CSV_LOOP.md (LOOP 5/6). Mismo mirror
que `apps/facturas/api/mixins/factura_import_list_mixin.py`, sin la
rama de Celery (aqui no hay umbral async -- `import_parser.MAX_ROWS`
simplemente rechaza archivos demasiado grandes, ver ese modulo).

Flujo: preview -> validate -> commit, con staging real
(EmpleadoImportBatch/Row) -- ningun Empleado se crea hasta commit, y solo
para filas VALID (ver import_batch_business_service.py).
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
from apps.empleados.api.serializers import (
    EmpleadoImportBatchSerializer,
    EmpleadoImportRowSerializer,
)
from apps.empleados.services.export_service import EmpleadoExportService
from apps.empleados.services.import_batch_business_service import (
    EmpleadoImportBusinessService,
    EmpleadoImportError,
)
from apps.empleados.services.import_batch_selectors import EmpleadoImportSelectors
from apps.empleados.services.import_parser import EmpleadoImportParsingError
from apps.empleados.services.import_template_service import EmpleadoImportTemplateService
from apps.perfil.services.crud_service import PerfilCRUDService

log_up = logging.getLogger("empleados")

_ALLOWED_EXTENSIONS = (".csv", ".xls", ".xlsx")


def _sanitize_filename(name: str) -> str:
    """Quita componentes de ruta y caracteres fuera de un set seguro (mismo
    criterio que `facturas/api/mixins/factura_import_list_mixin.py`)."""
    name = (name or "empleados").replace("\\", "/").rsplit("/", 1)[-1]
    name = re.sub(r"[^A-Za-z0-9._ -]", "_", name)
    return name[:255] or "empleados"


class EmpleadoImportMixin:
    """Mixin especializado para "Importar/Exportar Empleados" en EmpleadoViewSet."""

    @action(
        detail=False,
        methods=["post"],
        url_path="import/preview",
        parser_classes=[MultiPartParser, FormParser],
    )
    def import_preview(self, request: Request) -> Response:
        """
        POST /api/v1/empleados/import/preview/

        Body (multipart/form-data): file: <empleados.csv|.xls|.xlsx>

        Sube y parsea un archivo de empleados -- crea el expediente
        (staging) con TODAS sus filas en PENDING. Ningun Empleado se crea
        aqui. Si el mismo archivo (mismo sha256) ya fue subido antes para
        se devuelve el expediente existente, sin volver a
        parsear.
        """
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

        max_size_mb = getattr(settings, "EMPLEADO_IMPORT_MAX_SIZE_MB", 10)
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
            batch, reused = EmpleadoImportBusinessService.preview_batch(
                filename=filename, content=content, created_by=created_by
            )
        except EmpleadoImportParsingError as exc:
            # Mensajes de esta excepcion ya estan escritos en lenguaje de
            # usuario desde su origen (import_parser.py) -- se pasan tal
            # cual, a diferencia de una excepcion inesperada (abajo).
            log_up.warning("empleado_import_preview_failed", extra={"error": str(exc)[:300]})
            return Response(
                {"error": "parse_error", "message": str(exc)},
                status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            )
        except Exception:
            log_up.exception("empleado_import_preview_unexpected_error")
            return Response(
                {
                    "error": "parse_error",
                    "message": "No se pudo procesar el archivo. Verifique que el formato sea correcto e intente de nuevo.",
                },
                status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            )

        log_up.info(
            "empleado_import_preview_ok",
            extra={"batch_uuid": str(batch.uuid), "reused": reused},
        )
        data = EmpleadoImportBatchSerializer(batch).data
        data["reused"] = reused
        return Response(data, status=status.HTTP_200_OK)

    @action(detail=False, methods=["post"], url_path="import/validate", parser_classes=[JSONParser])
    def import_validate(self, request: Request) -> Response:
        """
        POST /api/v1/empleados/import/validate/
        Body (JSON): {"batch_uuid": "<uuid>"}

        Valida TODAS las filas del batch (campos obligatorios, catalogos
        EPS/AFP/ARL, email, fecha, duplicado contra Empleado real,
        Sede/Area por nombre). No crea ningun Empleado.
        """
        return self._import_transition(
            request,
            sync_fn_name="validate_batch",
        )

    @action(detail=False, methods=["post"], url_path="import/commit", parser_classes=[JSONParser])
    def import_commit(self, request: Request) -> Response:
        """
        POST /api/v1/empleados/import/commit/
        Body (JSON): {"batch_uuid": "<uuid>"}

        Unico paso que puede crear Empleados reales -- solo para filas
        VALID, via EmpleadoBusinessService.crear_empleado() (mismo
        codepath que el formulario manual). El batch debe estar READY
        (ya validado).
        """
        return self._import_transition(
            request,
            sync_fn_name="commit_batch",
        )

    def _import_transition(self, request: Request, *, sync_fn_name: str) -> Response:
        batch_uuid = request.data.get("batch_uuid")
        if not batch_uuid:
            return Response(
                {"error": "missing_batch_uuid", "message": "Falta 'batch_uuid'."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        batch = EmpleadoImportSelectors.get_batch(batch_uuid)
        if not batch:
            return Response(
                {"error": "not_found", "message": "Lote de importacion no encontrado."},
                status=status.HTTP_404_NOT_FOUND,
            )

        sync_fn = getattr(EmpleadoImportBusinessService, sync_fn_name)
        try:
            batch = sync_fn(batch)
        except EmpleadoImportError as exc:
            return Response(
                {"error": "invalid_state", "message": str(exc)},
                status=status.HTTP_409_CONFLICT,
            )
        except Exception:
            # El detalle tecnico (str(exc)) va SOLO al log -- nunca al
            # usuario final (podria ser un mensaje crudo de Postgres/
            # Python, ademas de un info-leak menor). Mismo criterio de
            # "traducir a lenguaje de usuario" que el resto de este modulo.
            log_up.exception(
                "empleado_import_transition_error", extra={"batch_uuid": str(batch_uuid)}
            )
            return Response(
                {
                    "error": "internal",
                    "message": "Ocurrió un error inesperado al procesar el lote. Intente de nuevo o contacte soporte.",
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        log_up.info(
            "empleado_import_transition_ok",
            extra={"batch_uuid": str(batch.uuid), "status": batch.status},
        )
        return Response(EmpleadoImportBatchSerializer(batch).data, status=status.HTTP_200_OK)

    # WARNING: el lookahead negativo en batch_uuid es OBLIGATORIO -- sin
    # el, este patron generico ("[^/]+") se registra ANTES que
    # import/preview|validate|commit|plantilla en el resolver de Django
    # (orden alfabetico de @action), y una request GET/POST a cualquiera de
    # esas rutas literales coincidiria primero aqui (batch_uuid="preview",
    # "plantilla", etc.) en vez de llegar a su propio metodo. Bug real ya
    # detectado y corregido una vez en `facturas` (via Playwright, no via
    # tests unitarios) -- se replico la proteccion aqui desde el principio,
    # pero **se olvido agregar "plantilla" a la lista** (agregada despues
    # de escribir este patron) -- confirmado 2026-10-08 por
    # test_plantilla_devuelve_xlsx_descargable, que SI lo detecto (la
    # ventaja real de un test de contrato HTTP sobre uno que solo llama al
    # business_service). Corregido agregando "plantilla" a la exclusion.
    @action(
        detail=False,
        methods=["get"],
        url_path=r"import/(?P<batch_uuid>(?!(?:preview|validate|commit|plantilla)(?:/|$))[^/]+)",
    )
    def import_detail(self, request: Request, batch_uuid: str = None) -> Response:
        """GET /api/v1/empleados/import/{batch_uuid}/ -- estado + progreso del lote."""
        batch = EmpleadoImportSelectors.get_batch(batch_uuid)
        if not batch:
            return Response(
                {"error": "not_found", "message": "Lote de importacion no encontrado."},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(EmpleadoImportBatchSerializer(batch).data, status=status.HTTP_200_OK)

    @action(
        detail=False,
        methods=["get"],
        url_path=r"import/(?P<batch_uuid>(?!preview$|validate$|commit$)[^/]+)/rows",
    )
    def import_rows(self, request: Request, batch_uuid: str = None) -> Response:
        """
        GET /api/v1/empleados/import/{batch_uuid}/rows/
        Query params opcionales: ?status=VALID|INVALID|DUPLICATE_ROW|CREATED|FAILED
        """
        batch = EmpleadoImportSelectors.get_batch(batch_uuid)
        if not batch:
            return Response(
                {"error": "not_found", "message": "Lote de importacion no encontrado."},
                status=status.HTTP_404_NOT_FOUND,
            )

        status_filter = request.query_params.get("status")
        qs = EmpleadoImportSelectors.qs_rows(batch_uuid, status=status_filter)

        paginator = StandardResultsSetPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        serializer = EmpleadoImportRowSerializer(page, many=True)
        return paginator.get_paginated_response(serializer.data)

    @action(detail=False, methods=["get"], url_path="import/plantilla")
    def import_plantilla(self, request: Request) -> Response:
        """GET /api/v1/empleados/import/plantilla/ -- descarga la plantilla .xlsx."""
        contenido = EmpleadoImportTemplateService.generar_xlsx()
        response = HttpResponse(
            contenido,
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        response["Content-Disposition"] = 'attachment; filename="plantilla_empleados.xlsx"'
        return response

    @action(detail=False, methods=["get"], url_path="exportar")
    def exportar(self, request: Request) -> Response:
        """GET /api/v1/empleados/exportar/ -- exporta el listado completo a CSV."""
        contenido = EmpleadoExportService.generar_csv()
        response = HttpResponse(contenido, content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = 'attachment; filename="empleados.csv"'
        return response
