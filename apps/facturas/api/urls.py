"""
URLs de API para la app facturas v2.61.2.

# WARNING: API-First: Router DRF para endpoints REST.
Las vistas UI están en apps/facturas/ui_views.py (si existen).

Arquitectura:
- Todas las rutas están bajo /api/v1/facturas/ (app directa)
- Usa routers de DRF para generar endpoints automáticamente
- Referencia: https://www.django-rest-framework.org/api-guide/routers/

# WARNING: IMPORTANTE: El include en config/api_urls.py es `path('facturas/', include(...))`,
por lo que el router debe registrar con ruta vacía "" para generar /api/v1/facturas/

# WARNING: v2.61.2: OPTIMIZACIONES:
- Pre-validación de idempotencia (CUFE/CUDE) antes del parsing completo
- Batch processing: soporte para files[] (múltiples archivos)
- Silent Success: actualización automática de FacturaAnexos si XML es más completo
"""

from django.urls import path
from rest_framework.routers import DefaultRouter

from apps.facturas.api.conciliacion_views import ConciliacionDianViewSet
from apps.facturas.api.plantillas import PlantillaFacturaViewSet
from apps.facturas.api.propuesta_views import PropuestaCorreccionViewSet
from apps.facturas.api.revision_manual_views import FacturaRevisionManualViewSet
from apps.facturas.api.views_mail_ingestion import (
    MailAttachmentRecordsAPIView,
    MailIngestionCandidateIgnoreAPIView,
    MailIngestionCandidateRevalidateAPIView,
    MailIngestionCandidateXMLAPIView,
    MailIngestionImportSelectedAPIView,
    MailIngestionPendingAPIView,
    MailIngestionPendingImportAPIView,
    MailIngestionPendingSummaryAPIView,
    MailIngestionReprocessAPIView,
    MailIngestionRunCandidatesAPIView,
    MailIngestionRunCreateAPIView,
    MailIngestionRunDetailAPIView,
    MailIngestionRunDocumentsAPIView,
    MailIngestionRunsListAPIView,
    MailIngestionScanAPIView,
    MailIngestionScanDetailAPIView,
    MailIngestionSearchAPIView,
    MailPdfSinXmlAPIView,
    MailScanMemoryAPIView,
)
from apps.facturas.api.viewsets import FacturaViewSet, ItemFacturaViewSet, NotaCreditoViewSet

# # WARNING: DEPRECATED v2.40: datatables.py eliminado - usar GET /api/v1/facturas/ con StandardResultsSetPagination

# Router para esta app
router = DefaultRouter(trailing_slash=True)

# Registrar ViewSets
# # WARNING: CRÍTICO: Orden de registro importa - rutas específicas ANTES de ruta vacía ""
# Si r'' está primero, captura todas las rutas (greedy matching) y notas-credito nunca se alcanza
# # WARNING: IMPORTANTE: Registrar con ruta vacía "" porque el include en config/api_urls.py es path('facturas/', ...)
# Esto genera rutas como: /api/v1/facturas/ (list), /api/v1/facturas/{id}/ (detail)
router.register(
    r"notas-credito", NotaCreditoViewSet, basename="nota-credito"
)  # # WARNING: ANTES de r''
router.register(r"conciliacion-dian", ConciliacionDianViewSet, basename="conciliacion-dian")
router.register(
    r"revision-manual", FacturaRevisionManualViewSet, basename="factura-revision-manual"
)
router.register(r"plantillas", PlantillaFacturaViewSet, basename="factura-plantillas")
router.register(r"propuestas-dian", PropuestaCorreccionViewSet, basename="propuesta-dian")
router.register(
    r"items-factura", ItemFacturaViewSet, basename="item-factura"
)  # # WARNING: ANTES de r''
router.register(
    r"", FacturaViewSet, basename="factura"
)  # # WARNING: AL FINAL para evitar greedy matching

# URLs generadas por el router
# Endpoints disponibles:
# - GET /api/v1/facturas/ (list facturas con paginación)
# - GET /api/v1/facturas/{uuid}/ (retrieve factura)
# - DELETE /api/v1/facturas/{uuid}/ (delete factura)
# - GET /api/v1/facturas/summary/ (resumen de facturación neta)
# - POST /api/v1/facturas/upload-ubl/ (upload UBL file - single o batch)
#   # WARNING: v2.61.2: Soporta batch processing con files[] (múltiples archivos)
#   # WARNING: v2.61.2: Pre-validación de idempotencia (CUFE/CUDE) antes del parsing completo
# - POST /api/v1/facturas/upload-document/ (upload documento universal - XML/PDF)
#   # WARNING: LOOP 15 (PLAN_FACTURAS_IMPORTACION_LISTADOS_DIAN...): pese al
#   nombre historico, XLS/CSV/TXT NO se procesan aqui (415 explicito) -- son
#   listados DIAN (manifiestos), no XML UBL. Usar import-list/preview|validate|commit/.
# - GET /api/v1/facturas/ingest/{task_id}/status/ (estado de ingesta asíncrona)
# - POST /api/v1/facturas/create-from-dto/ (crear factura desde DTO canónico)
#   # WARNING: v4.0.0: endpoints duplicados `importar-ubl`/`materialize` (ya deprecados,
#   delegaban al mismo pipeline que upload-ubl/create-from-dto) fueron ELIMINADOS.
#   Usar upload-ubl/ o create-from-dto/.
# - POST /api/v1/facturas/import-list/preview/ -> /validate/ -> /commit/
#   (LOOP 4/13: "Importar Listado DIAN" CSV/XLS/XLSX -- manifiesto para
#   conciliar, NUNCA sustituye el XML UBL; ver FacturaImportListMixin)
# - GET /api/v1/facturas/import-list/{batch_uuid}/ (estado + progreso del lote)
# - GET /api/v1/facturas/import-list/{batch_uuid}/rows/ (filas del lote con su matching)
# - GET /api/v1/facturas/{uuid}/xml/ (obtener XML de factura)
# - GET /api/v1/facturas/{uuid}/app-response/ (obtener ApplicationResponse XML)
# - GET /api/v1/facturas/gestor-offcanvas/ (renderizar offcanvas de gestor)
# - GET/POST/DELETE /api/v1/facturas/items-factura/ (CRUD items de factura)
# - GET/DELETE /api/v1/facturas/notas-credito/ (CRUD notas de crédito)
# - GET /api/v1/facturas/notas-credito/{id}/xml/ (obtener XML de nota de crédito)
# Ingesta por correo (Fase 6). Van ANTES de router.urls: FacturaViewSet esta
# registrado con prefijo vacio ({uuid}/...).
_INGESTA = "ingesta-correo/"
urlpatterns = [
    path(f"{_INGESTA}run/", MailIngestionRunCreateAPIView.as_view(), name="facturas_mail_run"),
    path(f"{_INGESTA}search/", MailIngestionSearchAPIView.as_view(), name="facturas_mail_search"),
    path(f"{_INGESTA}scan/", MailIngestionScanAPIView.as_view(), name="facturas_mail_scan"),
    path(
        f"{_INGESTA}pdf-sin-xml/",
        MailPdfSinXmlAPIView.as_view(),
        name="facturas_mail_pdf_sin_xml",
    ),
    path(
        f"{_INGESTA}reprocesar/",
        MailIngestionReprocessAPIView.as_view(),
        name="facturas_mail_reprocess",
    ),
    path(
        f"{_INGESTA}scans/<uuid:scan_id>/",
        MailIngestionScanDetailAPIView.as_view(),
        name="facturas_mail_scan_detail",
    ),
    path(
        f"{_INGESTA}attachments/",
        MailAttachmentRecordsAPIView.as_view(),
        name="facturas_mail_attachments",
    ),
    path(f"{_INGESTA}memoria/", MailScanMemoryAPIView.as_view(), name="facturas_mail_scan_memory"),
    path(f"{_INGESTA}runs/", MailIngestionRunsListAPIView.as_view(), name="facturas_mail_runs"),
    path(
        f"{_INGESTA}runs/<uuid:run_uuid>/",
        MailIngestionRunDetailAPIView.as_view(),
        name="facturas_mail_run_detail",
    ),
    path(
        f"{_INGESTA}runs/<uuid:run_uuid>/documents/",
        MailIngestionRunDocumentsAPIView.as_view(),
        name="facturas_mail_run_documents",
    ),
    path(
        f"{_INGESTA}runs/<uuid:run_uuid>/candidates/",
        MailIngestionRunCandidatesAPIView.as_view(),
        name="facturas_mail_run_candidates",
    ),
    path(
        f"{_INGESTA}runs/<uuid:run_uuid>/import-selected/",
        MailIngestionImportSelectedAPIView.as_view(),
        name="facturas_mail_import_selected",
    ),
    path(
        f"{_INGESTA}pending/", MailIngestionPendingAPIView.as_view(), name="facturas_mail_pending"
    ),
    path(
        f"{_INGESTA}pending/import-selected/",
        MailIngestionPendingImportAPIView.as_view(),
        name="facturas_mail_pending_import",
    ),
    path(
        f"{_INGESTA}pending/summary/",
        MailIngestionPendingSummaryAPIView.as_view(),
        name="facturas_mail_pending_summary",
    ),
    path(
        f"{_INGESTA}candidates/<uuid:candidate_uuid>/ignore/",
        MailIngestionCandidateIgnoreAPIView.as_view(),
        name="facturas_mail_candidate_ignore",
    ),
    path(
        f"{_INGESTA}candidates/<uuid:candidate_uuid>/revalidate/",
        MailIngestionCandidateRevalidateAPIView.as_view(),
        name="facturas_mail_candidate_revalidate",
    ),
    path(
        f"{_INGESTA}candidates/<uuid:candidate_uuid>/xml/",
        MailIngestionCandidateXMLAPIView.as_view(),
        name="facturas_mail_candidate_xml",
    ),
    *router.urls,
]

# # WARNING: v2.61.2: DOCUMENTACIÓN DE ENDPOINTS OPTIMIZADOS
#
# BATCH PROCESSING (upload-ubl):
# POST /api/v1/facturas/upload-ubl/
# Body (multipart/form-data):
#   - file: <archivo.xml> (archivo único)
#   - files[]: <archivo1.xml>, <archivo2.xml>, ... (múltiples archivos - batch)
# Query params:
#   - async=true|false: Modo asíncrono (default: true)
#   - preview=true|false: Modo preview (default: false)
# Returns (single file):
#   - 201 Created: Factura creada
#   - 200 OK: Factura ya existe (idempotente) o duplicado detectado por pre-validación
#   - 202 Accepted: Tarea async encolada (si async=true)
# Returns (batch):
#   - 200 OK: {"creados": X, "duplicados": Y, "errores": Z, "resultados": [...]}
#
# PRE-VALIDACIÓN DE IDEMPOTENCIA:
# - Extrae CUFE/CUDE usando regex rápida antes del parsing completo
# - Si CUFE ya existe, retorna 200 OK inmediatamente sin parsing
# - Reduce tiempo de respuesta para archivos duplicados
#
# SILENT SUCCESS:
# - Si factura existe, actualiza FacturaAnexos si el XML nuevo es más completo
# - Compara tamaño del XML y actualiza solo si el nuevo es más largo
#
# TRANSACTION.ATOMIC OPTIMIZADO:
# - Solo envuelve persistencia, no parsing
# - Mejora rendimiento al no bloquear BD durante parsing
