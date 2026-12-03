"""
API de la correlacion de pagos del extracto con los soportes del correo.

`enfoque=extracto` (por defecto, decision del usuario 2026-11-11): parte de los abonos sin aplicar y consulta el
buzon solo si el extracto no basta o el abono cubre varias facturas. `enfoque=soportes`: parte de los soportes
del correo (auditoria de lo indexado: huerfanos, duplicados, vinculos inconsistentes, riesgo de doble pago).

Modos de `ejecutar/`: `dry_run` (no escribe nada) y `proponer` (Fase 3: guarda la bandeja de propuestas; no
crea pagos ni cambia saldos). Confirmar/rechazar es la Fase 4.
"""

from datetime import date

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.decorators import action
from rest_framework.exceptions import MethodNotAllowed
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.bancos.models import CorrelacionEvento, CorrelacionLote, CorrelacionPropuesta
from apps.bancos.services.correlacion_aplicacion_service import CorrelacionAplicacionService
from apps.bancos.services.correlacion_pagos_service import (
    CorrelacionExtractoPrimeroService,
    CorrelacionPagosService,
)
from apps.bancos.services.correlacion_propuestas_service import CorrelacionPropuestasService
from apps.bancos.services.correlacion_revision_service import CorrelacionRevisionService
from apps.core.api.base import BaseModelViewSet
from apps.core.api.eliminacion import EliminacionEnCascadaMixin
from apps.core.api.mixins import ServiceErrorMixin
from apps.core.api.pagination import StandardResultsSetPagination
from apps.core.api.permissions import IsOperadorOrAdminOrReadOnly

ENFOQUES = ("extracto", "soportes")
MODOS = ("dry_run", "proponer")


class CorrelacionFiltrosSerializer(serializers.Serializer):
    desde = serializers.DateField(required=False)
    hasta = serializers.DateField(required=False)
    cuenta = serializers.UUIDField(required=False)
    enfoque = serializers.CharField(required=False, default="extracto")

    def validate_enfoque(self, valor):
        if valor not in ENFOQUES:
            raise serializers.ValidationError(f"Use uno de: {', '.join(ENFOQUES)}.")
        return valor


class CorrelacionEjecutarSerializer(CorrelacionFiltrosSerializer):
    modo = serializers.CharField(required=False, default="dry_run")

    def validate_modo(self, valor):
        if valor not in MODOS:
            raise serializers.ValidationError(
                f"Use uno de: {', '.join(MODOS)}. Confirmar pagos se hace desde la bandeja."
            )
        return valor

    def validate(self, attrs):
        if attrs.get("modo") == "proponer" and attrs.get("enfoque", "extracto") != "extracto":
            raise serializers.ValidationError(
                {"enfoque": "Las propuestas parten del extracto (enfoque=extracto)."}
            )
        return attrs


def _simular(datos: dict) -> dict:
    desde: date | None = datos.get("desde")
    hasta: date | None = datos.get("hasta")
    motor = (
        CorrelacionExtractoPrimeroService
        if datos.get("enfoque", "extracto") == "extracto"
        else CorrelacionPagosService
    )
    return motor.simular(desde, hasta, datos.get("cuenta"))


class CorrelacionReporteView(APIView):
    """GET: reporte de la correlacion en simulacion (cualquier rol autenticado; no escribe nada)."""

    permission_classes = [IsOperadorOrAdminOrReadOnly]

    @extend_schema(
        parameters=[
            OpenApiParameter("desde", OpenApiTypes.DATE, required=False),
            OpenApiParameter("hasta", OpenApiTypes.DATE, required=False),
            OpenApiParameter("cuenta", OpenApiTypes.UUID, required=False),
            OpenApiParameter(
                "enfoque",
                OpenApiTypes.STR,
                required=False,
                description="extracto (por defecto) o soportes",
            ),
        ],
        responses={200: OpenApiTypes.OBJECT},
    )
    def get(self, request):
        ser = CorrelacionFiltrosSerializer(data=request.query_params)
        if not ser.is_valid():  # convencion del proyecto: validacion -> 422
            return Response(ser.errors, status=status.HTTP_422_UNPROCESSABLE_ENTITY)
        return Response(_simular(ser.validated_data))


class CorrelacionLoteSerializer(serializers.ModelSerializer):
    iniciado_por = serializers.SerializerMethodField()

    class Meta:
        model = CorrelacionLote
        fields = [
            "uuid",
            "estado",
            "origen",
            "iniciado_por",
            "reglas_version",
            "filtros",
            "resumen",
            "created_at",
            "terminado_en",
        ]
        read_only_fields = fields

    def get_iniciado_por(self, obj) -> str:
        return _nombre_de(obj.iniciado_por)


class CorrelacionEjecutarView(APIView):
    """
    POST (OPERADOR/ADMIN): `modo=dry_run` devuelve el reporte sin escribir nada; `modo=proponer` guarda la
    bandeja de propuestas (idempotente; un lote a la vez: 409 `lote_en_curso`). Ninguno crea pagos.
    """

    permission_classes = [IsOperadorOrAdminOrReadOnly]

    @extend_schema(request=CorrelacionEjecutarSerializer, responses={200: OpenApiTypes.OBJECT})
    def post(self, request):
        ser = CorrelacionEjecutarSerializer(data=request.data)
        if not ser.is_valid():  # convencion del proyecto: validacion -> 422
            return Response(ser.errors, status=status.HTTP_422_UNPROCESSABLE_ENTITY)
        datos = ser.validated_data
        if datos["modo"] == "dry_run":
            return Response(_simular(datos))
        from apps.perfil.services.crud_service import PerfilCRUDService

        lote = CorrelacionPropuestasService.proponer(
            datos.get("desde"),
            datos.get("hasta"),
            datos.get("cuenta"),
            perfil=PerfilCRUDService.perfil_de(request.user),
        )
        return Response({"modo": "proponer", **CorrelacionLoteSerializer(lote).data})


class CorrelacionPropuestaSerializer(serializers.ModelSerializer):
    movimiento = serializers.SerializerMethodField()
    soporte = serializers.SerializerMethodField()
    cliente = serializers.SerializerMethodField()
    lote = serializers.UUIDField(source="lote.uuid", read_only=True, allow_null=True)
    revisado_por = serializers.SerializerMethodField()
    aplicado_por = serializers.SerializerMethodField()
    aplicaciones = serializers.SerializerMethodField()

    class Meta:
        model = CorrelacionPropuesta
        fields = [
            "revisado_por",
            "revisado_en",
            "uuid",
            "estado",
            "resultado",
            "motivo_buzon",
            "banda",
            "movimiento",
            "soporte",
            "cliente",
            "valor_movimiento",
            "diferencia_valor",
            "asignaciones",
            "observacion",
            "reglas_version",
            "motivo_estado",
            "estado_aplicacion",
            "aplicado_por",
            "aplicado_en",
            "aplicaciones",
            "lote",
            "vista_en",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields

    def get_movimiento(self, obj) -> dict:
        tx = obj.transaccion
        return {
            "uuid": str(tx.uuid),
            "fecha": tx.fecha.isoformat(),
            "descripcion": tx.descripcion,
            "valor": f"{tx.valor:.2f}",
            "cuenta": tx.extracto.cuenta.nombre,
            # Fase 6: la conciliacion bancaria del movimiento, aparte del vinculo con el soporte.
            "conciliado": tx.conciliado,
        }

    def get_soporte(self, obj) -> dict | None:
        s = obj.soporte
        if s is None:
            return None
        return {
            "uuid": str(s.uuid),
            "asunto": s.asunto,
            "remitente": s.remitente,
            "fecha_pago": s.fecha_pago.isoformat() if s.fecha_pago else None,
            "valor": f"{s.monto:.2f}" if s.monto is not None else None,
        }

    def get_revisado_por(self, obj) -> str:
        return _nombre_de(obj.revisado_por)

    def get_aplicado_por(self, obj) -> str:
        return _nombre_de(obj.aplicado_por)

    def get_aplicaciones(self, obj) -> list[dict]:
        """Aplicaciones bancarias que hizo esta propuesta al aplicarse a Cartera (vacio si no se aplico)."""
        return [
            {
                "uuid": str(a.uuid),
                "factura_uuid": str(a.referencia_uuid) if a.referencia_uuid else None,
                "monto": f"{a.monto_aplicado:.2f}",
                "fecha": a.fecha_aplicacion.isoformat(),
            }
            for a in obj.aplicaciones.all()
        ]

    def get_cliente(self, obj) -> dict | None:
        ev = obj.evidencia or {}
        lectura = ev.get("lectura_con_soporte") or ev.get("lectura_extracto") or {}
        return lectura.get("cliente")


class CorrelacionEventoSerializer(serializers.ModelSerializer):
    actor = serializers.SerializerMethodField()

    class Meta:
        model = CorrelacionEvento
        fields = [
            "accion",
            "estado_anterior",
            "estado_posterior",
            "motivo",
            "detalle",
            "actor",
            "created_at",
        ]
        read_only_fields = fields

    def get_actor(self, obj) -> str:
        return _nombre_de(obj.actor)


def _nombre_de(perfil) -> str:
    user = getattr(perfil, "user", None)
    return (user.get_full_name() or user.get_username()) if user else ""


class CorrelacionPropuestaDetalleSerializer(CorrelacionPropuestaSerializer):
    eventos = CorrelacionEventoSerializer(many=True, read_only=True)

    class Meta(CorrelacionPropuestaSerializer.Meta):
        fields = [*CorrelacionPropuestaSerializer.Meta.fields, "evidencia", "eventos"]
        read_only_fields = fields


class CorrelacionRevisionSerializer(serializers.Serializer):
    motivo = serializers.CharField(required=False, allow_blank=True, default="", max_length=2000)


class _FiltrosBandejaSerializer(serializers.Serializer):
    estado = serializers.CharField(required=False, allow_blank=True)
    resultado = serializers.CharField(required=False, allow_blank=True)
    aplicacion = serializers.CharField(required=False, allow_blank=True)
    cliente = serializers.UUIDField(required=False)
    desde = serializers.DateField(required=False)
    hasta = serializers.DateField(required=False)


class CorrelacionPropuestaViewSet(EliminacionEnCascadaMixin, ServiceErrorMixin, BaseModelViewSet):
    """
    Bandeja de propuestas de correlacion (las genera `ejecutar/` con `modo=proponer`).
    GET lista (por defecto las abiertas: `estado=PROPUESTA`; `estado=TODAS` para todas; filtros `resultado`,
    `cliente`, `desde`, `hasta`); GET {uuid}/ trae la evidencia completa y los eventos de revision.
    Fase 5 (OPERADOR/ADMIN): POST {uuid}/aplicar/ (reparte el cobro en Cartera por las aplicaciones de Bancos) y
    {uuid}/reintentar-aplicacion/ (si Cartera fallo); filtro `aplicacion` (SIN_APLICAR, PENDIENTE_APLICACION,
    APLICADA).
    Fase 4 (OPERADOR/ADMIN): POST {uuid}/confirmar/ (vincula el soporte con el movimiento; no crea pagos),
    {uuid}/rechazar/ y {uuid}/revertir/ (motivo obligatorio). Estado no permitido: 409 `estado_no_permitido`.
    """

    queryset = CorrelacionPropuesta.objects.all()
    serializer_class = CorrelacionPropuestaSerializer
    http_method_names = ["get", "post", "delete", "head", "options"]
    pagination_class = StandardResultsSetPagination
    renderer_classes = [JSONRenderer]
    permission_classes = [IsOperadorOrAdminOrReadOnly]

    def get_serializer_class(self):
        return (
            CorrelacionPropuestaDetalleSerializer
            if self.action == "retrieve"
            else CorrelacionPropuestaSerializer
        )

    @extend_schema(
        parameters=[
            OpenApiParameter("estado", OpenApiTypes.STR, required=False),
            OpenApiParameter("resultado", OpenApiTypes.STR, required=False),
            OpenApiParameter("aplicacion", OpenApiTypes.STR, required=False),
            OpenApiParameter("cliente", OpenApiTypes.UUID, required=False),
            OpenApiParameter("desde", OpenApiTypes.DATE, required=False),
            OpenApiParameter("hasta", OpenApiTypes.DATE, required=False),
        ]
    )
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    def get_queryset(self):
        qs = CorrelacionPropuesta.objects.select_related(
            "transaccion", "transaccion__extracto__cuenta", "soporte", "lote"
        ).order_by("transaccion__fecha", "id")
        qs = qs.select_related("aplicado_por__user", "revisado_por__user").prefetch_related(
            "aplicaciones"
        )
        if self.action != "list":
            return qs.prefetch_related("eventos__actor__user")
        filtros = _FiltrosBandejaSerializer(data=self.request.query_params)
        filtros.is_valid(raise_exception=True)  # un uuid o fecha mal escritos no llegan al ORM
        p = {k: v for k, v in filtros.validated_data.items() if v not in (None, "")}
        estado = (p.get("estado") or "PROPUESTA").upper()
        if estado != "TODAS":
            qs = qs.filter(estado=estado)
        if p.get("aplicacion"):
            qs = qs.filter(estado_aplicacion=p["aplicacion"].upper())
        if p.get("resultado"):
            qs = qs.filter(resultado=p["resultado"].upper())
        if p.get("cliente"):
            qs = qs.filter(cliente_uuid=p["cliente"])
        if p.get("desde"):
            qs = qs.filter(transaccion__fecha__gte=p["desde"])
        if p.get("hasta"):
            qs = qs.filter(transaccion__fecha__lte=p["hasta"])
        return qs

    @extend_schema(exclude=True)  # las crea el motor con ejecutar/ modo=proponer
    def create(self, request, *args, **kwargs):
        raise MethodNotAllowed("POST")

    def _revisar(self, request, accion):
        from apps.perfil.services.crud_service import PerfilCRUDService

        ser = CorrelacionRevisionSerializer(data=request.data)
        if not ser.is_valid():  # convencion del proyecto: validacion -> 422
            return Response(ser.errors, status=status.HTTP_422_UNPROCESSABLE_ENTITY)
        propuesta = self.get_object()
        try:
            accion(
                propuesta, PerfilCRUDService.perfil_de(request.user), ser.validated_data["motivo"]
            )
        except serializers.ValidationError as exc:
            return self.handle_service_error(exc)
        propuesta = self.get_queryset().get(pk=propuesta.pk)
        return Response(CorrelacionPropuestaDetalleSerializer(propuesta).data)

    @extend_schema(
        request=CorrelacionRevisionSerializer,
        responses={200: CorrelacionPropuestaDetalleSerializer},
    )
    @action(detail=True, methods=["post"])
    def confirmar(self, request, uuid=None):
        return self._revisar(request, CorrelacionRevisionService.confirmar)

    @extend_schema(
        request=CorrelacionRevisionSerializer,
        responses={200: CorrelacionPropuestaDetalleSerializer},
    )
    @action(detail=True, methods=["post"])
    def rechazar(self, request, uuid=None):
        return self._revisar(request, CorrelacionRevisionService.rechazar)

    @extend_schema(
        request=CorrelacionRevisionSerializer,
        responses={200: CorrelacionPropuestaDetalleSerializer},
    )
    @action(detail=True, methods=["post"])
    def revertir(self, request, uuid=None):
        return self._revisar(request, CorrelacionRevisionService.revertir)

    @extend_schema(
        request=CorrelacionRevisionSerializer,
        responses={200: CorrelacionPropuestaDetalleSerializer},
    )
    @action(detail=True, methods=["post"], url_path="aplicar")
    def aplicar(self, request, uuid=None):
        """Fase 5: aplica a Cartera el reparto de una propuesta CONFIRMADA (una sola vez)."""
        return self._revisar(request, CorrelacionAplicacionService.aplicar)

    @extend_schema(
        request=CorrelacionRevisionSerializer,
        responses={200: CorrelacionPropuestaDetalleSerializer},
    )
    @action(detail=True, methods=["post"], url_path="reintentar-aplicacion")
    def reintentar_aplicacion(self, request, uuid=None):
        """Fase 5: reintenta en Cartera lo que quedo PENDIENTE_APLICACION (no crea aplicaciones nuevas)."""
        return self._revisar(request, CorrelacionAplicacionService.reintentar)


# ---------------------------------------------------------------- Fase 6: discrepancias y reporte
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
ESTADOS_LECTURA = (
    "CLARO_POR_EXTRACTO",
    "RESUELTO_CON_SOPORTE",
    "REVISION_MANUAL",
    "SOPORTE_YA_USADO_EN_CARTERA",
    "EXPLICADO_FUERA_DE_CARTERA",
)


class DiscrepanciasFiltrosSerializer(serializers.Serializer):
    desde = serializers.DateField(required=False)
    hasta = serializers.DateField(required=False)
    cuenta = serializers.UUIDField(required=False)
    cliente = serializers.UUIDField(required=False)
    extracto = serializers.UUIDField(
        required=False, help_text="Limita a la cuenta y el mes del extracto."
    )
    estado = serializers.CharField(required=False, allow_blank=True)

    def validate_estado(self, valor):
        valor = (valor or "").strip().upper()
        if valor and valor not in ESTADOS_LECTURA:
            raise serializers.ValidationError(
                f"Estado no valido. Use: {', '.join(ESTADOS_LECTURA)}."
            )
        return valor or None

    def validate(self, attrs):
        if attrs.get("extracto"):
            import calendar

            from apps.bancos.models import ExtractoBancario

            ext = (
                ExtractoBancario.objects.select_related("cuenta")
                .filter(uuid=attrs["extracto"])
                .first()
            )
            if ext is None:
                raise serializers.ValidationError({"extracto": "El extracto no existe."})
            attrs["cuenta"] = ext.cuenta.uuid
            attrs["desde"] = date(ext.anio, ext.mes, 1)
            attrs["hasta"] = date(ext.anio, ext.mes, calendar.monthrange(ext.anio, ext.mes)[1])
        if attrs.get("desde") and attrs.get("hasta") and attrs["desde"] > attrs["hasta"]:
            raise serializers.ValidationError({"hasta": "Debe ser posterior a 'desde'."})
        return attrs


_PARAMS_DISCREPANCIAS = [
    OpenApiParameter("desde", OpenApiTypes.DATE, required=False),
    OpenApiParameter("hasta", OpenApiTypes.DATE, required=False),
    OpenApiParameter("cuenta", OpenApiTypes.UUID, required=False),
    OpenApiParameter("cliente", OpenApiTypes.UUID, required=False),
    OpenApiParameter("extracto", OpenApiTypes.UUID, required=False),
    OpenApiParameter("estado", OpenApiTypes.STR, required=False, enum=list(ESTADOS_LECTURA)),
]


def _bandejas(request):
    from apps.bancos.services.correlacion_discrepancias_service import (
        CorrelacionDiscrepanciasService,
    )

    ser = DiscrepanciasFiltrosSerializer(data=request.query_params)
    if not ser.is_valid():
        return None, Response(ser.errors, status=status.HTTP_422_UNPROCESSABLE_ENTITY)
    d = ser.validated_data
    return (
        CorrelacionDiscrepanciasService.bandejas(
            d.get("desde"), d.get("hasta"), d.get("cuenta"), d.get("cliente"), d.get("estado")
        ),
        None,
    )


class CorrelacionDiscrepanciasView(APIView):
    """GET (Fase 6, solo lectura, todos los roles): bandejas de movimientos sin soporte, soportes sin
    movimiento y discrepancias, con el estado de conciliacion bancaria de cada movimiento."""

    permission_classes = [IsOperadorOrAdminOrReadOnly]

    @extend_schema(parameters=_PARAMS_DISCREPANCIAS, responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        datos, error = _bandejas(request)
        return error or Response(datos)


class CorrelacionDiscrepanciasExportarView(APIView):
    """GET (Fase 6): el mismo reporte en Excel (Resumen, Movimientos sin soporte, Soportes sin movimiento,
    Discrepancias)."""

    permission_classes = [IsOperadorOrAdminOrReadOnly]

    @extend_schema(parameters=_PARAMS_DISCREPANCIAS, responses={(200, XLSX): OpenApiTypes.BINARY})
    def get(self, request):
        from django.http import HttpResponse

        from apps.bancos.services.correlacion_discrepancias_export import exportar_xlsx
        from apps.empresa.models import Empresa

        datos, error = _bandejas(request)
        if error:
            return error
        empresa = Empresa.objects.first()
        contenido = exportar_xlsx(datos, empresa.razon_social if empresa else "")
        f = datos["filtros"]
        sufijo = "_".join(x for x in (f["desde"], f["hasta"]) if x) or "todo"
        resp = HttpResponse(contenido, content_type=XLSX)
        resp["Content-Disposition"] = f'attachment; filename="diferencias_bancos_{sufijo}.xlsx"'
        return resp
