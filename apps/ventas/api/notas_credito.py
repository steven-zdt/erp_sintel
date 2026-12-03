"""API de Ventas > Notas credito (2026-11-21). Montada en /api/v1/ventas/notas-credito/:

GET  /              notas credito de venta del ejercicio + cargas sin vincular, con KPIs (?buscar=)
POST /cargar/       sube XML o ZIP (multipart `archivos`), los lee y vincula a su factura (ADMIN/OPERADOR)
POST /leer/         solo lee un XML y muestra lo que trae, sin guardar (ADMIN/OPERADOR)
POST /sincronizar/  reintenta las pendientes de factura (ADMIN/OPERADOR)
"""

from __future__ import annotations

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.request import Request
from rest_framework.response import Response

from apps.core.api.base import BaseModelViewSet
from apps.core.api.eliminacion import EliminacionEnCascadaMixin
from apps.core.api.mixins import ServiceErrorMixin
from apps.core.api.permissions import IsAdminRole, IsOperadorOrAdmin, IsOperadorOrAdminOrReadOnly
from apps.ventas.models import CargaNotaCredito
from apps.ventas.services.notas_credito_correo_service import NotasCreditoCorreoService
from apps.ventas.services.notas_credito_service import NotasCreditoVentaService


class CargaNotaCreditoSerializer(serializers.ModelSerializer):
    class Meta:
        model = CargaNotaCredito
        fields = (
            "uuid",
            "nombre_archivo",
            "estado",
            "mensaje",
            "numero",
            "cude",
            "fecha_emision",
            "cliente_nit",
            "cliente_nombre",
            "subtotal",
            "impuestos",
            "total",
            "motivo",
            "ref_factura_numero",
            "ref_factura_cufe",
            "procesado_en",
        )
        read_only_fields = fields


class CargarNotasSerializer(serializers.Serializer):
    archivos = serializers.ListField(
        child=serializers.FileField(), allow_empty=False, help_text="XML o ZIP de notas credito"
    )


class BuscarCorreoSerializer(serializers.Serializer):
    desde = serializers.DateField()
    hasta = serializers.DateField()
    buzones = serializers.ListField(child=serializers.UUIDField(), required=False, allow_empty=True)


class ImportarCorreoSerializer(serializers.Serializer):
    candidatos = serializers.ListField(child=serializers.UUIDField(), allow_empty=False)


class AsociarNotaSerializer(serializers.Serializer):
    factura_numero = serializers.CharField(max_length=200)
    motivo = serializers.CharField(min_length=10)


class LeerNotaSerializer(serializers.Serializer):
    archivo = serializers.FileField(help_text="XML de la nota credito")


class NotaCreditoVentaViewSet(EliminacionEnCascadaMixin, ServiceErrorMixin, BaseModelViewSet):
    serializer_class = CargaNotaCreditoSerializer
    queryset = CargaNotaCredito.objects.all()
    permission_classes = [IsOperadorOrAdminOrReadOnly]
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    http_method_names = ["get", "post", "delete", "head", "options"]

    def get_queryset(self):
        return CargaNotaCredito.objects.order_by("-created_at")

    def _perfil(self):
        from apps.perfil.services.crud_service import PerfilCRUDService

        return PerfilCRUDService.perfil_de(self.request.user)

    @extend_schema(
        operation_id="ventas_notas_credito_list",
        parameters=[
            OpenApiParameter("buscar", str, required=False),
            OpenApiParameter("naturaleza", str, required=False, enum=["VENTA", "COMPRA"]),
        ],
        responses={200: OpenApiTypes.OBJECT},
    )
    def list(self, request: Request, *args, **kwargs) -> Response:
        return Response(
            NotasCreditoVentaService.listado(
                request.query_params.get("buscar", "").strip(),
                request.query_params.get("naturaleza", "VENTA").strip().upper(),
            )
        )

    @extend_schema(exclude=True)
    def create(self, request, *args, **kwargs):
        return Response(
            {"detail": "Use /cargar/ con el XML o ZIP de la nota credito."},
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    @extend_schema(
        request={"multipart/form-data": CargarNotasSerializer}, responses={200: OpenApiTypes.OBJECT}
    )
    @action(detail=False, methods=["post"], url_path="cargar")
    def cargar(self, request: Request) -> Response:
        archivos = request.FILES.getlist("archivos") or request.FILES.getlist("archivos[]")
        if not archivos:
            return Response({"archivos": ["Adjunte al menos un XML o ZIP."]}, status=422)
        cargas = NotasCreditoVentaService.cargar(
            [(f.name, f.read()) for f in archivos], perfil=self._perfil()
        )
        resumen: dict[str, int] = {}
        for c in cargas:
            resumen[c.estado] = resumen.get(c.estado, 0) + 1
        return Response(
            {"resumen": resumen, "resultados": CargaNotaCreditoSerializer(cargas, many=True).data}
        )

    @extend_schema(
        request={"multipart/form-data": LeerNotaSerializer}, responses={200: OpenApiTypes.OBJECT}
    )
    @action(detail=False, methods=["post"], url_path="leer")
    def leer(self, request: Request) -> Response:
        archivo = request.FILES.get("archivo")
        if not archivo:
            return Response({"archivo": ["Adjunte el XML."]}, status=422)
        leido = NotasCreditoVentaService.parsear(archivo.read(), archivo.name)
        datos = {
            k: (v.isoformat() if hasattr(v, "isoformat") else str(v) if v is not None else None)
            for k, v in leido.get("datos", {}).items()
        }
        return Response(
            {
                "ok": leido["ok"],
                "estado": leido.get("estado"),
                "mensaje": leido.get("mensaje"),
                "datos": datos,
            }
        )

    @extend_schema(request=None, responses={200: OpenApiTypes.OBJECT})
    @action(detail=False, methods=["post"], url_path="sincronizar")
    def sincronizar(self, request: Request) -> Response:
        return Response(NotasCreditoVentaService.sincronizar())

    def get_permissions(self):
        if self.action == "asociar":
            return [IsAdminRole()]
        if self.action and self.action.startswith("correo_"):
            return [IsOperadorOrAdmin()]
        return super().get_permissions()

    @extend_schema(request=AsociarNotaSerializer, responses={200: CargaNotaCreditoSerializer})
    @action(detail=True, methods=["post"], url_path="asociar")
    def asociar(self, request: Request, uuid=None) -> Response:
        entrada = AsociarNotaSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        carga = self.get_object()
        carga = NotasCreditoVentaService.asociar(
            carga,
            entrada.validated_data["factura_numero"],
            entrada.validated_data["motivo"],
            perfil=self._perfil(),
        )
        return Response(CargaNotaCreditoSerializer(carga).data)

    @extend_schema(
        request={"multipart/form-data": LeerNotaSerializer}, responses={200: OpenApiTypes.OBJECT}
    )
    @action(detail=False, methods=["post"], url_path="importar-reporte-dian")
    def importar_reporte_dian(self, request: Request) -> Response:
        archivo = request.FILES.get("archivo")
        if not archivo or not archivo.name.lower().endswith((".xlsx", ".xlsm")):
            return Response(
                {"archivo": ["Adjunte el reporte de documentos de la DIAN (.xlsx)."]}, status=422
            )
        return Response(
            NotasCreditoVentaService.importar_reporte_dian(archivo.read(), archivo.name)
        )

    # ------------------------------------------------------------------ correo (mail digester)
    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    @action(detail=False, methods=["get"], url_path="correo/buzones")
    def correo_buzones(self, request: Request) -> Response:
        return Response({"buzones": NotasCreditoCorreoService.buzones()})

    @extend_schema(request=BuscarCorreoSerializer, responses={202: OpenApiTypes.OBJECT})
    @action(detail=False, methods=["post"], url_path="correo/buscar")
    def correo_buscar(self, request: Request) -> Response:
        entrada = BuscarCorreoSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        d = entrada.validated_data
        escaneos = NotasCreditoCorreoService.buscar(
            d["desde"], d["hasta"], [str(u) for u in d.get("buzones") or []], perfil=self._perfil()
        )
        return Response({"escaneos": escaneos}, status=status.HTTP_202_ACCEPTED)

    @extend_schema(
        parameters=[
            OpenApiParameter(
                "scan_ids", str, required=True, description="scan_id separados por coma"
            )
        ],
        responses={200: OpenApiTypes.OBJECT},
    )
    @action(detail=False, methods=["get"], url_path="correo/progreso")
    def correo_progreso(self, request: Request) -> Response:
        ids = [x.strip() for x in request.query_params.get("scan_ids", "").split(",") if x.strip()]
        return Response({"escaneos": NotasCreditoCorreoService.progreso(ids)})

    @extend_schema(
        parameters=[
            OpenApiParameter(
                "todas", bool, required=False, description="incluir las que ya estan en el ERP"
            )
        ],
        responses={200: OpenApiTypes.OBJECT},
    )
    @action(detail=False, methods=["get"], url_path="correo/candidatos")
    def correo_candidatos(self, request: Request) -> Response:
        todas = request.query_params.get("todas", "").lower() in ("1", "true", "si")
        return Response(NotasCreditoCorreoService.candidatos(solo_pendientes=not todas))

    @extend_schema(request=ImportarCorreoSerializer, responses={200: OpenApiTypes.OBJECT})
    @action(detail=False, methods=["post"], url_path="correo/importar")
    def correo_importar(self, request: Request) -> Response:
        entrada = ImportarCorreoSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        return Response(
            NotasCreditoCorreoService.importar(
                [str(u) for u in entrada.validated_data["candidatos"]], perfil=self._perfil()
            )
        )
