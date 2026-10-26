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

Lectura: autenticados; escritura (encolar, importar): ADMIN. Todo por uuid.
No se porto el preview sincronico del CRM (preview/ + update-inbox-state/): su
frontend no tenia llamadores (ver services/mail_ingestion_service.py).
"""

import logging

from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import generics, status
from rest_framework.authentication import SessionAuthentication
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.authentication import JWTAuthentication

from apps.core.api.permissions import IsOperadorOrAdminOrReadOnly
from apps.empresa.models import MailInboxConfig
from apps.facturas.api.serializers import (
    DocumentProcessingSerializer,
    ImportSelectedCandidatesSerializer,
    MailIngestionCandidateSerializer,
    MailIngestionRunCreateSerializer,
    MailIngestionRunDetailSerializer,
    MailIngestionRunListSerializer,
    MailIngestionSearchCreateSerializer,
)
from apps.facturas.models import DocumentProcessing, MailIngestionCandidate, MailIngestionRun
from apps.facturas.services import mail_ingestion_service
from apps.facturas.services.selectors import MAX_INLINE_BYTES
from apps.perfil.services.crud_service import PerfilCRUDService

logger = logging.getLogger(__name__)

_CONFIG_NO_ENCONTRADA = {
    "error": "config_not_found",
    "message": "La configuracion de buzon no existe o no esta activa.",
}


class _MailIngestionBase:
    authentication_classes = [JWTAuthentication, SessionAuthentication]
    permission_classes = [
        IsOperadorOrAdminOrReadOnly
    ]  # OPERADOR y ADMIN cargan e ingestan (decision 2026-10-24)

    @staticmethod
    def _iso(fecha):
        # DateField entrega date; el payload de Celery es JSON.
        return fecha.isoformat() if fecha else None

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
            )
        except MailInboxConfig.DoesNotExist:
            return Response(_CONFIG_NO_ENCONTRADA, status=status.HTTP_404_NOT_FOUND)
        return self._aceptado(run)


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
            run=run, candidate_uuids=serializer.validated_data["candidate_uuids"]
        )
        return Response(resultado)


class MailIngestionCandidateXMLAPIView(_MailIngestionBase, APIView):
    @extend_schema(responses={(200, "application/xml"): OpenApiTypes.STR})
    def get(self, request, candidate_uuid):
        candidate = get_object_or_404(MailIngestionCandidate, uuid=candidate_uuid)
        xml_bytes = candidate.xml_text.encode("utf-8")
        response = HttpResponse(xml_bytes, content_type="application/xml")
        response["X-Content-Type-Options"] = "nosniff"
        if len(xml_bytes) > MAX_INLINE_BYTES:
            nombre = (candidate.source_filename or f"candidato-{candidate.uuid}.xml").replace(
                '"', ""
            )
            response["Content-Disposition"] = f'attachment; filename="{nombre}"'
        return response
