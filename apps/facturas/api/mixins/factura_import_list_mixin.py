"""
FacturaImportListMixin — endpoints de "Importar Listado DIAN" (CSV/XLS/XLSX)
(PLAN_FACTURAS_IMPORTACION_LISTADOS_DIAN_CSV_XLS_XLSX_LOOP.md LOOP 4/9/10).

Flujo: preview -> validate -> commit, con staging real (FacturaImportBatch/
Row) -- ninguna Factura se crea hasta commit, y solo para filas con
suficiente evidencia (ver import_batch_business_service.py).
"""

import logging
import re

from django.conf import settings
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.request import Request
from rest_framework.response import Response

from apps.core.api.pagination import StandardResultsSetPagination
from apps.core.api.permissions import IsOperadorOrAdminOrReadOnly
from apps.facturas.services.import_batch_business_service import (
    FacturaImportError,
)
from apps.facturas.services.import_batch_selectors import FacturaImportSelectors
from apps.perfil.services.crud_service import PerfilCRUDService

log_up = logging.getLogger("facturas")

_ALLOWED_EXTENSIONS = (".csv", ".xls", ".xlsx")


def _sanitize_filename(name: str) -> str:
    """Quita componentes de ruta y caracteres fuera de un set seguro (LOOP 10)."""
    name = (name or "listado").replace("\\", "/").rsplit("/", 1)[-1]
    name = re.sub(r"[^A-Za-z0-9._ -]", "_", name)
    return name[:255] or "listado"


def _batch_log_fields(batch, *, request_id, usuario) -> dict:
    """
    LOOP 14: campos minimos de auditoria por lote -- NUNCA incluye contenido
    de archivo/XML ni credenciales, solo metadatos y contadores.
    """
    return {
        "request_id": request_id,
        "usuario": usuario,
        "batch_uuid": str(batch.uuid),
        # "filename" (no "upload_filename") choca con el atributo reservado
        # LogRecord.filename (el .py donde se emite el log) -- KeyError real
        # visto con pytest: "Attempt to overwrite 'filename' in LogRecord".
        "upload_filename": batch.filename,
        "sha256": batch.sha256,
        "format": batch.format,
        "status": batch.status,
        "rows_total": batch.rows_total,
        "rows_valid": batch.rows_valid,
        "rows_invalid": batch.rows_invalid,
        "rows_matched": batch.rows_matched,
        "rows_duplicate": batch.rows_duplicate,
        "rows_created": batch.rows_created,
        "started_at": batch.created_at.isoformat() if batch.created_at else None,
        "finished_at": batch.finished_at.isoformat() if batch.finished_at else None,
    }


class FacturaImportListMixin:
    """Mixin especializado para "Importar Listado DIAN" en FacturaViewSet."""

    @action(
        detail=False,
        methods=["post"],
        url_path="import-list/preview",
        permission_classes=[IsOperadorOrAdminOrReadOnly],
        parser_classes=[MultiPartParser, FormParser],
    )
    def import_list_preview(self, request: Request) -> Response:
        """
        POST /api/v1/facturas/import-list/preview/

        Body (multipart/form-data):
        - file: <listado.csv|.xls|.xlsx>
        - sheet_name: (opcional) nombre/indice de hoja para Excel

        Sube y parsea un listado DIAN -- crea el expediente (staging) con
        TODAS sus filas en PENDING. Ninguna Factura se crea aqui (LOOP 5
        gate). Si el mismo archivo (mismo sha256) ya fue subido antes para
        esta empresa, se devuelve el expediente existente (LOOP 8), sin
        volver a parsear.
        """
        from apps.facturas.api.serializers import FacturaImportBatchSerializer
        from apps.facturas.services.import_batch_business_service import (
            FacturaImportBusinessService,
        )

        rid = request.META.get("REQUEST_ID", "-")

        file = request.FILES.get("file")
        if not file:
            return Response(
                {"error": "missing_file", "message": "Falta archivo (campo 'file')."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        filename = _sanitize_filename(file.name)
        if not filename.lower().endswith(_ALLOWED_EXTENSIONS):
            return Response(
                {
                    "error": "unsupported_extension",
                    "message": f"Extension no soportada. Permitidas: {_ALLOWED_EXTENSIONS}",
                },
                status=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            )

        max_size_mb = getattr(settings, "FACTURA_IMPORT_LIST_MAX_SIZE_MB", 15)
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

        sheet_name = request.data.get("sheet_name") or None
        created_by = PerfilCRUDService.perfil_de(request.user)
        max_rows = getattr(settings, "FACTURA_IMPORT_LIST_MAX_ROWS", 50000)

        try:
            batch, reused = FacturaImportBusinessService.preview_batch(
                filename=filename,
                content=content,
                sheet_name=sheet_name,
                created_by=created_by,
                max_rows=max_rows,
            )
        except Exception as exc:
            log_up.warning(
                "import_list_preview_failed",
                extra={"request_id": rid, "error": str(exc)[:300]},
            )
            return Response(
                {"error": "parse_error", "message": str(exc)},
                status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            )

        log_up.info(
            "import_list_preview_ok",
            extra={
                **_batch_log_fields(
                    batch,
                    request_id=rid,
                    usuario=getattr(request.user, "email", None) or str(request.user),
                ),
                "reused": reused,
            },
        )
        data = FacturaImportBatchSerializer(batch).data
        data["reused"] = reused
        return Response(data, status=status.HTTP_200_OK)

    @action(
        detail=False,
        methods=["post"],
        url_path="import-list/validate",
        permission_classes=[IsOperadorOrAdminOrReadOnly],
        parser_classes=[JSONParser],
    )
    def import_list_validate(self, request: Request) -> Response:
        """
        POST /api/v1/facturas/import-list/validate/
        Body (JSON): {"batch_uuid": "<uuid>"}

        Corre matching (LOOP 6) + deteccion de duplicados (LOOP 8) sobre
        TODAS las filas del batch. No crea ninguna Factura. Si el batch
        supera FACTURA_IMPORT_LIST_ASYNC_THRESHOLD filas, se delega a
        Celery y se responde 202 (LOOP 9) -- consultar progreso via
        GET .../import-list/{uuid}/.
        """
        return self._import_list_transition(
            request,
            expected_status_error="El batch debe estar en PREVIEW para validarse.",
            sync_fn_name="validate_batch",
            task_name="apps.facturas.tasks.validate_import_batch_task",
        )

    @action(
        detail=False,
        methods=["post"],
        url_path="import-list/commit",
        permission_classes=[IsOperadorOrAdminOrReadOnly],
        parser_classes=[JSONParser],
    )
    def import_list_commit(self, request: Request) -> Response:
        """
        POST /api/v1/facturas/import-list/commit/
        Body (JSON): {"batch_uuid": "<uuid>"}

        Unico paso que puede crear Facturas reales (LOOP 7) -- solo para
        filas NEW_PENDING_DOCUMENT con evidencia suficiente (numero + ambos
        NIT). El batch debe estar READY (ya validado). Igual que validate,
        se delega a Celery si supera el umbral de filas (LOOP 9).
        """
        return self._import_list_transition(
            request,
            expected_status_error="El batch debe estar READY (validado) para importarse.",
            sync_fn_name="commit_batch",
            task_name="apps.facturas.tasks.commit_import_batch_task",
        )

    def _import_list_transition(
        self, request: Request, *, expected_status_error: str, sync_fn_name: str, task_name: str
    ) -> Response:
        from apps.facturas.api.serializers import FacturaImportBatchSerializer
        from apps.facturas.services import import_batch_business_service as ibs

        rid = request.META.get("REQUEST_ID", "-")

        batch_uuid = request.data.get("batch_uuid")
        if not batch_uuid:
            return Response(
                {"error": "missing_batch_uuid", "message": "Falta 'batch_uuid'."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        batch = FacturaImportSelectors.get_batch(batch_uuid)
        if not batch:
            return Response(
                {"error": "not_found", "message": "Lote de importacion no encontrado."},
                status=status.HTTP_404_NOT_FOUND,
            )

        usuario = getattr(request.user, "email", None) or str(request.user)

        threshold = getattr(settings, "FACTURA_IMPORT_LIST_ASYNC_THRESHOLD", 500)
        if batch.rows_total > threshold:
            from celery import current_app

            current_app.send_task(task_name, args=[str(batch.uuid)])
            log_up.info(
                "import_list_transition_async_enqueued",
                extra={
                    **_batch_log_fields(batch, request_id=rid, usuario=usuario),
                    "task": task_name,
                },
            )
            return Response(
                {
                    "batch_uuid": str(batch.uuid),
                    "status": "queued",
                    "message": "Lote grande -- procesando en segundo plano. Consulte el progreso en GET .../import-list/{uuid}/.",
                },
                status=status.HTTP_202_ACCEPTED,
            )

        sync_fn = getattr(ibs.FacturaImportBusinessService, sync_fn_name)
        try:
            batch = sync_fn(batch)
        except FacturaImportError as exc:
            return Response(
                {"error": "invalid_state", "message": str(exc) or expected_status_error},
                status=status.HTTP_409_CONFLICT,
            )
        except Exception as exc:
            log_up.exception(
                "import_list_transition_error",
                extra={"request_id": rid, "batch_uuid": str(batch_uuid)},
            )
            return Response(
                {"error": "internal", "message": str(exc)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        log_up.info(
            "import_list_transition_ok",
            extra=_batch_log_fields(batch, request_id=rid, usuario=usuario),
        )
        return Response(FacturaImportBatchSerializer(batch).data, status=status.HTTP_200_OK)

    @action(
        detail=False,
        methods=["get"],
        url_path=r"import-list/(?P<batch_uuid>(?!(?:preview|validate|commit)(?:/|$))[^/]+)",
    )
    def import_list_detail(self, request: Request, batch_uuid: str = None) -> Response:
        """
        GET /api/v1/facturas/import-list/{batch_uuid}/ -- estado + progreso del lote (LOOP 9).

        ⚠️ El lookahead negativo en batch_uuid es obligatorio: sin el, este
        patron (generico, "[^/]+") se registra ANTES que
        import-list/preview|validate|commit/ en el resolver de Django (orden
        alfabetico de @action -- "detail" < "preview"), y al resolver POST
        import-list/preview/ coincide primero aqui (batch_uuid="preview"),
        devolviendo 405 Method Not Allowed en vez de llegar a
        import_list_preview(). Bug real, detectado con Playwright en
        navegador real (no por los tests unitarios/de integracion, que
        llaman al business_service directamente sin pasar por el router).
        """
        from apps.facturas.api.serializers import FacturaImportBatchSerializer

        batch = FacturaImportSelectors.get_batch(batch_uuid)
        if not batch:
            return Response(
                {"error": "not_found", "message": "Lote de importacion no encontrado."},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(FacturaImportBatchSerializer(batch).data, status=status.HTTP_200_OK)

    @action(
        detail=False,
        methods=["get"],
        url_path=r"import-list/(?P<batch_uuid>(?!preview$|validate$|commit$)[^/]+)/rows",
    )
    def import_list_rows(self, request: Request, batch_uuid: str = None) -> Response:
        """
        GET /api/v1/facturas/import-list/{batch_uuid}/rows/
        Query params opcionales: ?status=NEW_PENDING_DOCUMENT|MATCH_EXACT|...
        """
        from apps.facturas.api.serializers import FacturaImportRowSerializer

        batch = FacturaImportSelectors.get_batch(batch_uuid)
        if not batch:
            return Response(
                {"error": "not_found", "message": "Lote de importacion no encontrado."},
                status=status.HTTP_404_NOT_FOUND,
            )

        status_filter = request.query_params.get("status")
        qs = FacturaImportSelectors.qs_rows(batch_uuid, status=status_filter)

        paginator = StandardResultsSetPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        serializer = FacturaImportRowSerializer(page, many=True)
        return paginator.get_paginated_response(serializer.data)
