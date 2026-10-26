"""
API del servicio RUT Digest (POST /api/v1/documentos/rut/digest/).

Guarda el PDF (soporte) y devuelve el resultado normalizado para que el formulario se autocomplete y
el usuario lo revise. Crear el cliente es otro paso (con confirmacion). El OCR tarda ~2 minutos: por defecto
el trabajo va a Celery y se consulta con GET; `modo=sync` procesa en la misma peticion (dev/pruebas).
"""

from __future__ import annotations

from django.conf import settings
from django.http import FileResponse, HttpResponse
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.models import ArchivoRut
from apps.core.rut_archivos import guardar_pdf
from services.rut_digest.contracts import PdfInvalidoError, RutDigestError
from services.rut_digest.serializadores import FORMATOS, serializar
from services.rut_digest.servicio import validar_pdf
from services.rut_digest.trabajos import (
    FALLIDO,
    LISTO,
    crear_trabajo,
    descartar_trabajo,
    digest_rut_task,
    ejecutar,
    leer_trabajo,
)

from .permissions import IsOperadorOrAdmin


def _error(codigo: str, mensaje: str, http: int, detalle: object = None) -> Response:
    return Response({"codigo": codigo, "mensaje": mensaje, "detalle": detalle}, status=http)


def _respuesta_trabajo(job_id: str, trabajo: dict, formato: str) -> Response:
    if trabajo["estado"] == FALLIDO:
        e = trabajo["error"]
        return _error(e["codigo"], e["mensaje"], e["http"])
    cuerpo = {
        "id": job_id,
        "estado": trabajo["estado"],
        "archivo_rut_uuid": trabajo.get("archivo_rut_uuid", ""),
    }
    if trabajo["estado"] != LISTO:
        return Response(cuerpo, status=status.HTTP_202_ACCEPTED)
    resultado = trabajo["resultado"]
    if formato != "json":
        contenido, tipo = serializar(resultado["datos"], formato)
        return HttpResponse(contenido, content_type=f"{tipo}; charset=utf-8")
    return Response({**cuerpo, **resultado})


PARAM_FORMATO = OpenApiParameter(
    "formato", str, description="json (defecto), csv o xml", enum=list(FORMATOS)
)


class RutDigestView(APIView):
    """Recibe un RUT en PDF y devuelve (o encola) su lectura normalizada."""

    permission_classes = [IsOperadorOrAdmin]
    parser_classes = [MultiPartParser]

    @extend_schema(
        request={
            "multipart/form-data": {
                "type": "object",
                "properties": {"archivo": {"type": "string", "format": "binary"}},
            }
        },
        parameters=[
            PARAM_FORMATO,
            OpenApiParameter(
                "modo", str, description="async (defecto) o sync", enum=["async", "sync"]
            ),
        ],
        responses={200: dict, 202: dict, 400: dict, 422: dict, 503: dict},
    )
    def post(self, request):
        formato = request.query_params.get("formato", "json")
        if formato not in FORMATOS:
            return _error("formato_invalido", f"formato no soportado: {formato}", 400)
        archivo = request.FILES.get("archivo")
        if archivo is None:
            return _error("sin_archivo", "falta el archivo PDF (campo 'archivo')", 400)
        try:
            contenido = archivo.read()
            validar_pdf(contenido)
        except PdfInvalidoError as exc:
            return _error(exc.codigo, str(exc), exc.http_status)

        # El PDF queda guardado ya (antes del OCR, aunque la lectura falle) para control y soporte.
        archivo_rut = guardar_pdf(contenido, getattr(archivo, "name", ""), request.user)
        job_id = crear_trabajo(request.user.pk, contenido, str(archivo_rut.uuid))
        if request.query_params.get("modo") == "sync":
            return _respuesta_trabajo(job_id, ejecutar(job_id), formato)
        try:
            digest_rut_task.delay(job_id)
        except Exception as exc:  # noqa: BLE001 - sin broker la cola no acepta trabajos
            descartar_trabajo(job_id)
            return _error(
                "cola_no_disponible",
                "no hay cola de trabajos disponible; use modo=sync",
                503,
                str(exc)[:200] if settings.DEBUG else None,
            )
        return Response(
            {"id": job_id, "estado": "PENDIENTE", "archivo_rut_uuid": str(archivo_rut.uuid)},
            status=status.HTTP_202_ACCEPTED,
        )


class RutDigestEstadoView(APIView):
    """Consulta de un trabajo: 202 mientras procesa; 200 con el resultado; codigos de error si fallo."""

    permission_classes = [IsOperadorOrAdmin]

    @extend_schema(
        parameters=[PARAM_FORMATO],
        responses={200: dict, 202: dict, 404: dict, 422: dict, 503: dict},
    )
    def get(self, request, job_id: str):
        formato = request.query_params.get("formato", "json")
        if formato not in FORMATOS:
            return _error("formato_invalido", f"formato no soportado: {formato}", 400)
        trabajo = leer_trabajo(job_id, request.user.pk)
        if trabajo is None:
            return _error("trabajo_no_encontrado", "el trabajo no existe o expiro", 404)
        return _respuesta_trabajo(job_id, trabajo, formato)


__all__ = ["RutDigestError", "RutDigestEstadoView", "RutDigestView"]


def _meta(a: ArchivoRut) -> dict:
    return {
        "uuid": str(a.uuid),
        "nombre_original": a.nombre_original,
        "sha256": a.sha256,
        "tamano": a.tamano,
        "subido_por": a.subido_por.email if a.subido_por_id else None,
        "subido_en": a.created_at,
        "entidad_tipo": a.entidad_tipo,
        "entidad_ref": a.entidad_ref,
        "vinculado_en": a.vinculado_en,
    }


class RutArchivoListView(APIView):
    """Soporte: PDFs de RUT guardados, filtrables por `entidad` (EMPRESA/CLIENTE/PROVEEDOR) y `ref`."""

    permission_classes = [IsOperadorOrAdmin]

    @extend_schema(
        operation_id="documentos_rut_archivos_listar",
        parameters=[
            OpenApiParameter("entidad", str, enum=[e.value for e in ArchivoRut.Entidad]),
            OpenApiParameter(
                "ref", str, description="uuid del cliente/proveedor; pk de la empresa"
            ),
        ],
        responses={200: dict},
    )
    def get(self, request):
        qs = ArchivoRut.objects.select_related("subido_por")
        if entidad := request.query_params.get("entidad"):
            qs = qs.filter(entidad_tipo=entidad)
        if ref := request.query_params.get("ref"):
            qs = qs.filter(entidad_ref=ref)
        return Response([_meta(a) for a in qs[:200]])


class RutArchivoDescargaView(APIView):
    """Descarga autenticada del PDF guardado (vive en storage privado, nunca en MEDIA_ROOT)."""

    permission_classes = [IsOperadorOrAdmin]

    @extend_schema(
        operation_id="documentos_rut_archivos_descargar",
        responses={(200, "application/pdf"): bytes, 404: dict},
    )
    def get(self, request, archivo_uuid):
        registro = ArchivoRut.objects.filter(uuid=archivo_uuid).first()
        if registro is None or not registro.archivo.storage.exists(registro.archivo.name):
            return _error("archivo_no_encontrado", "el archivo del RUT no existe", 404)
        return FileResponse(
            registro.archivo.open("rb"),
            as_attachment=True,
            filename=registro.nombre_original or f"RUT-{registro.uuid}.pdf",
            content_type="application/pdf",
        )
