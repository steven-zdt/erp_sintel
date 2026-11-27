"""API de la ficha contable de los activos fijos y de su auxiliar conciliado con el mayor."""

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.decorators import action
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response

from apps.contabilidad.models import FichaActivoFijo
from apps.contabilidad.services import activos_service
from apps.contabilidad.services.estados_financieros import a_json
from apps.core.api.base import BaseModelViewSet
from apps.core.api.mixins import ServiceErrorMixin
from apps.core.api.permissions import IsAdminOrReadOnly, get_rol
from apps.core.api.renderers import SafeTemplateHTMLRenderer
from apps.core.ejercicios import fecha_referencia
from apps.inventario.models import ActivoFijo
from apps.perfil.services.crud_service import PerfilCRUDService

PARAMETRO_CORTE = OpenApiParameter(
    "corte", OpenApiTypes.DATE, description="Fecha de corte. Sin ella, hoy dentro del ejercicio."
)


class CorteSerializer(serializers.Serializer):
    corte = serializers.DateField(required=False)


class FichaActivoSerializer(serializers.Serializer):
    """Datos contables del activo. Solo se cambian los campos que se envian."""

    cuenta_costo = serializers.CharField(required=False, allow_blank=True, max_length=20)
    origen = serializers.ChoiceField(
        required=False, allow_blank=True, choices=FichaActivoFijo.Origen.choices
    )
    proveedor_nit = serializers.CharField(required=False, allow_blank=True, max_length=30)
    proveedor_nombre = serializers.CharField(required=False, allow_blank=True, max_length=255)
    factura_numero = serializers.CharField(required=False, allow_blank=True, max_length=80)
    titularidad_verificada = serializers.BooleanField(required=False)
    soporte = serializers.CharField(required=False, allow_blank=True, max_length=300)
    vida_util_meses = serializers.IntegerField(required=False, allow_null=True, min_value=0)
    valor_residual = serializers.DecimalField(
        required=False, allow_null=True, max_digits=15, decimal_places=2
    )
    metodo = serializers.ChoiceField(
        required=False, allow_blank=True, choices=FichaActivoFijo.Metodo.choices
    )
    fecha_inicio_depreciacion = serializers.DateField(required=False, allow_null=True)
    motivo = serializers.CharField(
        required=False, allow_blank=True, max_length=300, write_only=True
    )


class ActivoContableViewSet(ServiceErrorMixin, BaseModelViewSet):
    """
    GET /api/v1/contabilidad/activos-fijos/?corte=AAAA-MM-DD  -- auxiliar conciliado con el mayor
    GET /api/v1/contabilidad/activos-fijos/{uuid}/            -- ficha, faltantes e historial
    PUT /api/v1/contabilidad/activos-fijos/{uuid}/            -- guarda la ficha (ADMIN); no crea asientos
    El uuid es el del activo del inventario.
    """

    permission_classes = [IsAdminOrReadOnly]
    serializer_class = FichaActivoSerializer
    http_method_names = ["get", "put", "head", "options"]
    pagination_class = None
    queryset = ActivoFijo.objects.select_related("ficha_contable").order_by("codigo")

    def _corte(self, request):
        entrada = CorteSerializer(data=request.query_params)
        entrada.is_valid(raise_exception=True)
        return entrada.validated_data.get("corte") or fecha_referencia()

    @extend_schema(
        operation_id="contabilidad_activos_fijos_auxiliar",
        parameters=[PARAMETRO_CORTE],
        responses={200: OpenApiTypes.OBJECT},
    )
    def list(self, request, *args, **kwargs):
        return Response(a_json(activos_service.auxiliar(self._corte(request))))

    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    def retrieve(self, request, *args, **kwargs):
        return Response(a_json(activos_service.detalle(self.get_object())))

    @extend_schema(request=FichaActivoSerializer, responses={200: OpenApiTypes.OBJECT})
    def update(self, request, *args, **kwargs):
        activo = self.get_object()
        entrada = FichaActivoSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        datos = dict(entrada.validated_data)
        motivo = datos.pop("motivo", "")
        activos_service.guardar_ficha(
            activo, datos, motivo, PerfilCRUDService.perfil_de(request.user)
        )
        activo = self.get_queryset().get(pk=activo.pk)
        return Response(a_json(activos_service.detalle(activo)))

    @extend_schema(exclude=True)
    @action(
        detail=False,
        methods=["get"],
        url_path="render-offcanvas/auxiliar",
        renderer_classes=[SafeTemplateHTMLRenderer, JSONRenderer],
    )
    def auxiliar_offcanvas(self, request):
        return Response(
            activos_service.auxiliar(self._corte(request)),
            template_name="contabilidad/partials/offcanvas_aux_activos.html",
        )

    @extend_schema(exclude=True)
    @action(
        detail=True,
        methods=["get"],
        url_path="render-offcanvas/ficha",
        renderer_classes=[SafeTemplateHTMLRenderer, JSONRenderer],
    )
    def ficha_offcanvas(self, request, uuid=None):
        contexto = activos_service.detalle(self.get_object())
        contexto.update(
            cuentas=activos_service.cuentas_de_costo(),
            origenes=FichaActivoFijo.Origen.choices,
            metodos=FichaActivoFijo.Metodo.choices,
            puede_editar=get_rol(request.user) == "ADMIN",
        )
        return Response(contexto, template_name="contabilidad/partials/offcanvas_ficha_activo.html")
