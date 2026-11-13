"""
Endpoints de ingesta de facturas por correo (Fase 6), bajo /api/v1/facturas/ingesta-correo/.

- POST run/                          "Procesar Bandeja Completa" (202, Celery)
- POST search/                       busqueda por rango de fechas -> candidatos (202, Celery)
- GET  runs/                         historial de ejecuciones
- GET  runs/{uuid}/                  detalle (polling de progreso)
- GET  runs/{uuid}/documents/        resultado por documento
- GET  runs/{uuid}/candidates/       candidatos de una busqueda (?status=)
- POST runs/{uuid}/import-selected/  importa los candidatos elegidos
- GET  candidates/{uuid}/xml/        XML de un candidato
- GET  pending/                      LA BANDEJA: solo documentos pendientes de accion (?config_uuid=), paginada
- POST scan/                        escaneo completo por periodos (meses): el motor encadena lotes y periodos
- GET  scans/{scan_id}/              progreso agregado del escaneo
- GET  pending/summary/              contadores reales por estado sobre el registro duradero
- POST pending/import-selected/      carga los elegidos de la bandeja (de cualquier busqueda)
- POST candidates/{uuid}/ignore/     retira el documento de la bandeja (la huella se conserva)
- POST candidates/{uuid}/revalidate/ vuelve a analizar el XML pendiente

OPERADOR y ADMIN (VISOR no ve ni opera: los candidatos traen asunto, remitente y XML de terceros). Todo por uuid.
Un buzon admite un solo run activo (409 ingesta_en_curso). "Procesar bandeja completa" (run/) esta apagado por
defecto (403 direct_import_disabled): el flujo es buscar -> revisar -> seleccionar -> Cargar.
No se porto el preview sincronico del CRM (preview/ + update-inbox-state/): su
frontend no tenia llamadores (ver services/mail_ingestion_service.py).
"""

import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import generics, status
from rest_framework.authentication import SessionAuthentication
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.authentication import JWTAuthentication

from apps.core.api.permissions import IsOperadorOrAdmin
from apps.empresa.models import MailInboxConfig
from apps.facturas.api.serializers import (
    DocumentProcessingSerializer,
    ImportSelectedCandidatesSerializer,
    MailAttachmentRecordSerializer,
    MailIngestionCandidateSerializer,
    MailIngestionReprocessCreateSerializer,
    MailIngestionRunCreateSerializer,
    MailIngestionRunDetailSerializer,
    MailIngestionRunListSerializer,
    MailIngestionScanCreateSerializer,
    MailIngestionSearchCreateSerializer,
)
from apps.facturas.models import (
    DocumentProcessing,
    MailAttachmentRecord,
    MailIngestionCandidate,
    MailIngestionRun,
)
from apps.facturas.services import mail_ingestion_service, mail_inventory_service
from apps.facturas.services.selectors import MAX_INLINE_BYTES
from apps.perfil.services.crud_service import PerfilCRUDService

logger = logging.getLogger(__name__)

_CONFIG_NO_ENCONTRADA = {
    "error": "config_not_found",
    "message": "La configuracion de buzon no existe o no esta activa.",
}


class _MailIngestionBase:
    authentication_classes = [JWTAuthentication, SessionAuthentication]
    permission_classes = [IsOperadorOrAdmin]  # OPERADOR y ADMIN (decision 2026-10-24); VISOR no

    @staticmethod
    def _iso(fecha):
        # DateField entrega date; el payload de Celery es JSON.
        return fecha.isoformat() if fecha else None

    @staticmethod
    def _en_curso(exc) -> Response:
        return Response(
            {
                "error": "ingesta_en_curso",
                "message": "Este buzon ya tiene una busqueda en curso. Espere a que termine.",
                "run_uuid": str(exc.run.uuid),
            },
            status=status.HTTP_409_CONFLICT,
        )

    @staticmethod
    def _aceptado(run) -> Response:
        # Fuera de una transaccion el encolado (on_commit) ya ocurrio: si fallo,
        # el run quedo FAILED y se responde 503 en vez de un 202 que nunca avanza.
        run.refresh_from_db(fields=["status", "summary"])
        if run.summary.get("error") == mail_ingestion_service.ERROR_COLA_NO_DISPONIBLE:
            return Response(
                {
                    "error": "queue_unavailable",
                    "message": run.summary.get("error"),
                    "run_uuid": str(run.uuid),
                },
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        return Response(
            {"run_uuid": str(run.uuid), "status": run.status}, status=status.HTTP_202_ACCEPTED
        )


class MailIngestionRunCreateAPIView(_MailIngestionBase, APIView):
    @extend_schema(request=MailIngestionRunCreateSerializer, responses={202: OpenApiTypes.OBJECT})
    def post(self, request):
        serializer = MailIngestionRunCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        try:
            run = mail_ingestion_service.enqueue_mail_ingestion(
                config_uuid=data["config_uuid"],
                limit_messages=data["limit_messages"],
                started_by=PerfilCRUDService.perfil_de(request.user),
                date_from=self._iso(data.get("date_from")),
                date_to=self._iso(data.get("date_to")),
            )
        except MailInboxConfig.DoesNotExist:
            return Response(_CONFIG_NO_ENCONTRADA, status=status.HTTP_404_NOT_FOUND)
        except mail_ingestion_service.ImportacionDirectaDeshabilitadaError:
            return Response(
                {
                    "error": "direct_import_disabled",
                    "message": (
                        "La importacion directa esta deshabilitada: busque por rango de fechas, "
                        "revise los documentos y seleccione los que quiera Cargar."
                    ),
                },
                status=status.HTTP_403_FORBIDDEN,
            )
        except mail_ingestion_service.IngestaEnCursoError as exc:
            return self._en_curso(exc)
        return self._aceptado(run)


class MailIngestionSearchAPIView(_MailIngestionBase, APIView):
    @extend_schema(
        request=MailIngestionSearchCreateSerializer, responses={202: OpenApiTypes.OBJECT}
    )
    def post(self, request):
        serializer = MailIngestionSearchCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        try:
            run = mail_ingestion_service.enqueue_mail_search(
                config_uuid=data["config_uuid"],
                date_from=self._iso(data["date_from"]),
                date_to=self._iso(data["date_to"]),
                limit_messages=data["limit_messages"],
                started_by=PerfilCRUDService.perfil_de(request.user),
                after_uid=data.get("after_uid"),
                sender_filter=data.get("sender_filter") or None,
                rescan=data.get("rescan", False),
            )
        except MailInboxConfig.DoesNotExist:
            return Response(_CONFIG_NO_ENCONTRADA, status=status.HTTP_404_NOT_FOUND)
        except mail_ingestion_service.IngestaEnCursoError as exc:
            return self._en_curso(exc)
        return self._aceptado(run)


class MailIngestionReprocessAPIView(_MailIngestionBase, APIView):
    """Analiza desde los archivos exportados a disco, sin tocar el correo (202). Deja los hallazgos en la bandeja."""

    @extend_schema(
        request=MailIngestionReprocessCreateSerializer, responses={202: OpenApiTypes.OBJECT}
    )
    def post(self, request):
        serializer = MailIngestionReprocessCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            run = mail_ingestion_service.enqueue_reprocess_exported(
                config_uuid=serializer.validated_data["config_uuid"],
                started_by=PerfilCRUDService.perfil_de(request.user),
            )
        except MailInboxConfig.DoesNotExist:
            return Response(_CONFIG_NO_ENCONTRADA, status=status.HTTP_404_NOT_FOUND)
        except mail_ingestion_service.IngestaEnCursoError as exc:
            return self._en_curso(exc)
        return self._aceptado(run)


class MailIngestionScanAPIView(_MailIngestionBase, APIView):
    """Escaneo completo por periodos: el motor encadena los lotes y los meses (202 con scan_id)."""

    @extend_schema(request=MailIngestionScanCreateSerializer, responses={202: OpenApiTypes.OBJECT})
    def post(self, request):
        serializer = MailIngestionScanCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        try:
            scan_id, run = mail_ingestion_service.iniciar_escaneo(
                config_uuid=data["config_uuid"],
                date_from=data["date_from"],
                date_to=data["date_to"],
                tipo=data["tipo"],
                started_by=PerfilCRUDService.perfil_de(request.user),
                sender_filter=data.get("sender_filter") or None,
                rescan=data.get("rescan", False),
            )
        except MailInboxConfig.DoesNotExist:
            return Response(_CONFIG_NO_ENCONTRADA, status=status.HTTP_404_NOT_FOUND)
        except mail_ingestion_service.IngestaEnCursoError as exc:
            return self._en_curso(exc)
        except ValueError as exc:
            return Response(
                {"error": "rango_invalido", "message": str(exc)}, status=status.HTTP_400_BAD_REQUEST
            )
        respuesta = self._aceptado(run)
        if respuesta.status_code == status.HTTP_202_ACCEPTED:
            respuesta.data["scan_id"] = scan_id
        return respuesta


class MailIngestionScanDetailAPIView(_MailIngestionBase, APIView):
    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request, scan_id):
        resumen = mail_ingestion_service.resumen_escaneo(scan_id)
        if resumen is None:
            return Response(
                {"error": "scan_not_found", "message": "El escaneo no existe."},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(resumen)


class MailAttachmentRecordsAPIView(_MailIngestionBase, generics.ListAPIView):
    """Inventario por archivo. Filtros: ?config_uuid= (buzon), ?run_uuid=, ?outcome=, ?message_uid=, ?sha256=."""

    serializer_class = MailAttachmentRecordSerializer
    queryset = MailAttachmentRecord.objects.none()

    def get_queryset(self):
        qs = MailAttachmentRecord.objects.select_related("mailbox_config", "candidate")
        p = self.request.query_params
        if p.get("config_uuid"):
            qs = qs.filter(mailbox_config__uuid=p["config_uuid"])
        if p.get("run_uuid"):
            qs = qs.filter(run__uuid=p["run_uuid"])
        if p.get("outcome"):
            qs = qs.filter(outcome=p["outcome"])
        if p.get("message_uid"):
            qs = qs.filter(message_uid=p["message_uid"])
        if p.get("sha256"):
            qs = qs.filter(sha256=p["sha256"])
        return qs.order_by("-id")


class MailPdfSinXmlAPIView(_MailIngestionBase, generics.ListAPIView):
    """PDF de factura o nota que no llego en XML (?config_uuid= del buzon, obligatorio): lo que hay que pedir al emisor."""

    serializer_class = MailAttachmentRecordSerializer
    queryset = MailAttachmentRecord.objects.none()

    def list(self, request, *args, **kwargs):
        try:
            self._config = MailInboxConfig.objects.get(
                uuid=request.query_params.get("config_uuid") or ""
            )
        except MailInboxConfig.DoesNotExist, ValueError, DjangoValidationError:
            return Response(_CONFIG_NO_ENCONTRADA, status=status.HTTP_404_NOT_FOUND)
        return super().list(request, *args, **kwargs)

    def get_queryset(self):
        return (
            mail_inventory_service.pdfs_sin_xml(self._config)
            .select_related("mailbox_config", "candidate")
            .order_by("-received_at", "-id")
        )


class MailScanMemoryAPIView(_MailIngestionBase, APIView):
    """Memoria e historial de escaneo de UN buzon (?config_uuid= obligatorio): correos y archivos recorridos."""

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request):
        try:
            config = MailInboxConfig.objects.get(uuid=request.query_params.get("config_uuid") or "")
        except MailInboxConfig.DoesNotExist, ValueError, DjangoValidationError:
            return Response(_CONFIG_NO_ENCONTRADA, status=status.HTTP_404_NOT_FOUND)
        return Response(mail_inventory_service.resumen_memoria(config))


class MailIngestionRunsListAPIView(_MailIngestionBase, generics.ListAPIView):
    serializer_class = MailIngestionRunListSerializer
    queryset = MailIngestionRun.objects.only(
        "id", "uuid", "started_at", "finished_at", "status", "naturaleza", "counts"
    ).order_by("-started_at")


class MailIngestionRunDetailAPIView(_MailIngestionBase, generics.RetrieveAPIView):
    serializer_class = MailIngestionRunDetailSerializer
    queryset = MailIngestionRun.objects.all()
    lookup_field = "uuid"
    lookup_url_kwarg = "run_uuid"


class MailIngestionRunDocumentsAPIView(_MailIngestionBase, generics.ListAPIView):
    serializer_class = DocumentProcessingSerializer
    queryset = DocumentProcessing.objects.none()

    def get_queryset(self):
        run = get_object_or_404(MailIngestionRun, uuid=self.kwargs["run_uuid"])
        return DocumentProcessing.objects.filter(run=run).order_by("-created_at")


class MailIngestionRunCandidatesAPIView(_MailIngestionBase, generics.ListAPIView):
    serializer_class = MailIngestionCandidateSerializer
    queryset = MailIngestionCandidate.objects.none()

    def get_queryset(self):
        run = get_object_or_404(MailIngestionRun, uuid=self.kwargs["run_uuid"])
        return mail_ingestion_service.list_candidates(
            run, status=self.request.query_params.get("status") or None
        )


class MailIngestionImportSelectedAPIView(_MailIngestionBase, APIView):
    @extend_schema(request=ImportSelectedCandidatesSerializer, responses=OpenApiTypes.OBJECT)
    def post(self, request, run_uuid):
        serializer = ImportSelectedCandidatesSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        run = get_object_or_404(MailIngestionRun, uuid=run_uuid)
        resultado = mail_ingestion_service.import_selected_candidates(
            run=run,
            candidate_uuids=serializer.validated_data["candidate_uuids"],
            acted_by=PerfilCRUDService.perfil_de(request.user),
        )
        return Response(resultado)


class MailIngestionPendingAPIView(_MailIngestionBase, generics.ListAPIView):
    """La bandeja: solo lo que espera una accion del usuario, de cualquier busqueda, paginado."""

    serializer_class = MailIngestionCandidateSerializer
    queryset = MailIngestionCandidate.objects.none()

    def get_queryset(self):
        return mail_ingestion_service.pendientes(
            self.request.query_params.get("config_uuid") or None,
            self.request.query_params.get("status") or None,
        )


class MailIngestionPendingImportAPIView(_MailIngestionBase, APIView):
    """Cargar desde la bandeja: los uuid elegidos entre los pendientes de cualquier busqueda."""

    @extend_schema(request=ImportSelectedCandidatesSerializer, responses=OpenApiTypes.OBJECT)
    def post(self, request):
        serializer = ImportSelectedCandidatesSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return Response(
            mail_ingestion_service.import_selected_candidates(
                run=None,
                candidate_uuids=serializer.validated_data["candidate_uuids"],
                acted_by=PerfilCRUDService.perfil_de(request.user),
            )
        )


class MailIngestionPendingSummaryAPIView(_MailIngestionBase, APIView):
    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request):
        return Response(mail_ingestion_service.resumen_bandeja())


class _MailIngestionCandidateActionBase(_MailIngestionBase, APIView):
    accion = None

    @extend_schema(request=None, responses=MailIngestionCandidateSerializer)
    def post(self, request, candidate_uuid):
        candidate = get_object_or_404(MailIngestionCandidate, uuid=candidate_uuid)
        try:
            candidate = self.accion(candidate, PerfilCRUDService.perfil_de(request.user))
        except mail_ingestion_service.CandidatoNoElegibleError as exc:
            return Response(
                {"error": "not_eligible", "message": str(exc), "status": candidate.status},
                status=status.HTTP_409_CONFLICT,
            )
        return Response(MailIngestionCandidateSerializer(candidate).data)


class MailIngestionCandidateIgnoreAPIView(_MailIngestionCandidateActionBase):
    """Eliminar de la bandeja: transicion auditable a IGNORED; la huella se conserva (no reaparece)."""

    accion = staticmethod(mail_ingestion_service.ignorar_candidato)


class MailIngestionCandidateRevalidateAPIView(_MailIngestionCandidateActionBase):
    """Procesar/Validar: vuelve a analizar el XML guardado con la misma logica que la busqueda."""

    accion = staticmethod(mail_ingestion_service.revalidar_candidato)


class MailIngestionCandidateXMLAPIView(_MailIngestionBase, APIView):
    @extend_schema(responses={(200, "application/xml"): OpenApiTypes.STR})
    def get(self, request, candidate_uuid):
        candidate = get_object_or_404(MailIngestionCandidate, uuid=candidate_uuid)
        if not candidate.xml_text:
            return Response(
                {"error": "xml_purged", "message": "El contenido de este XML ya no esta guardado."},
                status=status.HTTP_404_NOT_FOUND,
            )
        xml_bytes = candidate.xml_text.encode("utf-8")
        response = HttpResponse(xml_bytes, content_type="application/xml")
        response["X-Content-Type-Options"] = "nosniff"
        if len(xml_bytes) > MAX_INLINE_BYTES:
            nombre = (candidate.source_filename or f"candidato-{candidate.uuid}.xml").replace(
                '"', ""
            )
            response["Content-Disposition"] = f'attachment; filename="{nombre}"'
        return response
