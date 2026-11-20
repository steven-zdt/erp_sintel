import datetime
import logging

from drf_spectacular.utils import extend_schema
from rest_framework import filters, status
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response

from apps.core.api.base import BaseModelViewSet
from apps.core.api.mixins import FechaEnEjercicioMixin, ServiceErrorMixin
from apps.core.api.pagination import StandardResultsSetPagination
from apps.core.api.permissions import IsAdminOrReadOnly, IsOperadorOrAdminOrReadOnly
from apps.core.api.renderers import SafeTemplateHTMLRenderer
from apps.core.datatable import ColumnFilter, ColumnFilterType, DataTableServer, DataTableSpec
from apps.ventas.api.serializers import (
    ResolucionFacturacionSerializer,
    VentaActualizacionSerializer,
    VentaDetailSerializer,
    VentaEntradaSerializer,
    VentaListSerializer,
)
from apps.ventas.models import ResolucionFacturacion, Venta
from apps.ventas.services.api_mixins import (
    ResolucionFacturacionServiceMixin,
    VentaServiceMixin,
)
from apps.ventas.services.selectors import VentaSelector

logger = logging.getLogger(__name__)


class VentaViewSet(FechaEnEjercicioMixin, VentaServiceMixin, ServiceErrorMixin, BaseModelViewSet):
    """Ventas comerciales: Service Layer (VentaServiceMixin -> VentaBusinessService)."""

    campo_fecha_ejercicio = "fecha_emision"

    queryset = Venta.objects.none()
    serializer_class = VentaDetailSerializer
    pagination_class = StandardResultsSetPagination
    permission_classes = [
        IsOperadorOrAdminOrReadOnly
    ]  # OPERADOR crea y edita ventas (decision 2026-10-24)
    parser_classes = [JSONParser, FormParser, MultiPartParser]
    renderer_classes = [JSONRenderer]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["observaciones", "numero_factura"]
    ordering_fields = ["fecha_emision", "total_neto", "created_at"]
    ordering = ["-created_at"]

    def get_queryset(self):
        if not hasattr(self, "action") or self.action is None:
            return Venta.objects.none()
        if self.action == "list":
            return self.get_qs_list()
        return self.get_qs_detail()

    def get_serializer_class(self):
        if self.action == "list":
            return VentaListSerializer
        return VentaDetailSerializer

    def get_object(self):
        uuid_val = self.kwargs.get(self.lookup_url_kwarg)
        obj = Venta.objects.filter(uuid=uuid_val).first()
        if not obj:
            from rest_framework.exceptions import NotFound

            raise NotFound("Venta no encontrada.")
        self.check_object_permissions(self.request, obj)
        return obj

    @action(detail=False, methods=["post"], url_path="dt")
    def dt(self, request):
        """
        Piloto DataTables 3.x + ColumnControl -- gate visual cerrado, ver
        docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md. Sirve el listado
        completo de Ventas (django-tables2/VentaTable retirados). Ver
        apps/core/datatable.py para el contrato server-side.
        """
        base_qs = VentaSelector.get_list()

        spec = DataTableSpec(
            fields_map={
                0: "cliente__razon_social",
                1: "fecha_emision",
                2: "estado",
                4: "total_neto",
            },
            search_fields=[
                "cliente__razon_social",
                "cliente__numero_documento",
                "numero_factura",
                "observaciones",
            ],
            base_qs=base_qs,
            serializer=VentaListSerializer,
            column_filters={
                0: ColumnFilter("cliente__razon_social", ColumnFilterType.ICONTAINS),
                1: ColumnFilter("fecha_emision", ColumnFilterType.DATE_RANGE),
                2: ColumnFilter("estado", ColumnFilterType.EXACT),
                3: ColumnFilter("numero_factura", ColumnFilterType.ICONTAINS),
                4: ColumnFilter("total_neto", ColumnFilterType.NUMBER_RANGE),
                # IVA AIU: el filtro va en la columna de acciones (true / false)
                6: ColumnFilter("aplica_aiu", ColumnFilterType.EXACT),
            },
        )
        return DataTableServer(spec).handle(request)

    # ------------------------------------------------------------------
    # CRUD
    # ------------------------------------------------------------------

    @extend_schema(request=VentaEntradaSerializer, responses={201: VentaDetailSerializer})
    def create(self, request, *args, **kwargs):
        payload = request.data if isinstance(request.data, dict) else dict(request.data)
        ok, result, status_code = self.service_crear_borrador(payload)
        if not ok:
            return Response(result, status=status_code)
        out = VentaDetailSerializer(result, context=self.get_serializer_context())
        return Response(out.data, status=status.HTTP_201_CREATED)

    @extend_schema(request=VentaActualizacionSerializer, responses={200: VentaDetailSerializer})
    def partial_update(self, request, *args, **kwargs):
        """
        REGRESION (2026-09-12, hallazgo V-2): VentaDetailSerializer marcaba
        todos sus campos read-only, asi que el UpdateModelMixin por defecto
        de ModelViewSet respondia 200 sin persistir ningun cambio. Se
        orquesta explicitamente igual que ResolucionFacturacionViewSet
        (mismo patron: ViewSet -> ServiceMixin -> BusinessService -> CRUD).
        """
        venta = self.get_object()
        payload = request.data if isinstance(request.data, dict) else dict(request.data)
        ok, result, status_code = self.service_actualizar_venta(
            str(venta.uuid),
            payload,
        )
        if not ok:
            return Response(result, status=status_code)
        out = VentaDetailSerializer(result, context=self.get_serializer_context())
        return Response(out.data, status=status.HTTP_200_OK)

    @extend_schema(request=VentaActualizacionSerializer, responses={200: VentaDetailSerializer})
    def update(self, request, *args, **kwargs):
        return self.partial_update(request, *args, **kwargs)

    @extend_schema(
        description=(
            "Anula la venta (solo en BORRADOR): no la borra, queda en estado ANULADA "
            "y sigue consultable. Responde 204."
        )
    )
    def destroy(self, request, *args, **kwargs):
        venta = self.get_object()
        ok, result, status_code = self.service_anular_venta(str(venta.uuid))
        if not ok:
            return Response(result, status=status_code)
        return Response(status=status.HTTP_204_NO_CONTENT)

    # ------------------------------------------------------------------
    # Acciones de estado
    # ------------------------------------------------------------------

    @action(detail=True, methods=["post"], url_path="procesar-facturar")
    def procesar_facturar(self, request, uuid=None):
        venta = self.get_object()
        payload = request.data if isinstance(request.data, dict) else dict(request.data)
        payload["cliente"] = (
            str(venta.cliente.uuid) if not payload.get("cliente") else payload["cliente"]
        )
        payload["fecha_emision"] = payload.get("fecha_emision") or str(venta.fecha_emision)
        payload.setdefault(
            "fecha_vencimiento", str(venta.fecha_vencimiento) if venta.fecha_vencimiento else None
        )
        payload.setdefault("observaciones", venta.observaciones or "")

        if not payload.get("items"):
            payload["items"] = [
                {
                    "descripcion": item.descripcion,
                    "cantidad": str(item.cantidad),
                    "precio_unitario": str(item.precio_unitario),
                    "porcentaje_iva": str(item.porcentaje_iva),
                    "producto_id": str(item.producto.uuid) if item.producto_id else None,
                    "servicio_id": str(item.servicio.uuid) if item.servicio_id else None,
                }
                for item in venta.items.select_related("producto", "servicio").all()
            ]

        # [COMERCIAL-04] venta_existente=venta: promueve esta misma fila en
        # vez de crear una hermana nueva; si ya estaba FACTURADA_DIAN, el
        # service devuelve status_code=200 (idempotente, no re-procesa).
        ok, result, status_code = self.service_procesar_y_facturar(
            payload,
            venta_existente=venta,
        )
        if not ok:
            return Response(result, status=status_code)
        out = VentaDetailSerializer(result, context=self.get_serializer_context())
        return Response(out.data, status=status_code)

    @action(detail=True, methods=["post"], url_path="anular")
    def anular(self, request, uuid=None):
        venta = self.get_object()
        ok, result, status_code = self.service_anular_venta(str(venta.uuid))
        if not ok:
            return Response(result, status=status_code)
        out = VentaDetailSerializer(result, context=self.get_serializer_context())
        return Response(out.data, status=status.HTTP_200_OK)

    @action(detail=True, methods=["post"], url_path="vincular-factura")
    def vincular_factura(self, request, uuid=None):
        """FACTURAS-UI-CRONO-01: el usuario elige manualmente una Factura
        ya existente (modulo Facturas, naturaleza VENTA) y la asocia a
        esta Venta -- nunca crea/emite una Factura nueva (la barrera
        fiscal de VENTAS-COMPRAS-FACTURAS-01 sigue intacta)."""
        venta = self.get_object()
        factura_uuid = request.data.get("factura_uuid")
        ok, result, status_code = self.service_vincular_factura_existente(
            venta,
            factura_uuid,
        )
        if not ok:
            return Response(result, status=status_code)
        out = VentaDetailSerializer(result, context=self.get_serializer_context())
        data = dict(out.data)
        advertencias = getattr(result, "_advertencias", None)
        if advertencias:
            data["advertencias"] = advertencias
        return Response(data, status=status.HTTP_200_OK)

    @action(detail=True, methods=["get", "patch"], url_path="gestion-pago")
    def gestion_pago(self, request, uuid=None):
        """Integracion Facturas<->Ventas: lectura/edicion de Gestion Manual
        de Pago (estado_pago, forma_pago, medio_pago_codigo, payment_due_date,
        fecha_pago) de la Factura vinculada a esta Venta. Factura sigue
        siendo el SSoT -- este endpoint es un pass-through delgado, nunca
        crea ni modifica datos fiscales."""
        venta = self.get_object()

        if request.method == "GET":
            out = VentaDetailSerializer(venta, context=self.get_serializer_context())
            return Response(out.data, status=status.HTTP_200_OK)

        ok, result, status_code = self.service_actualizar_gestion_pago(
            venta,
            request.data,
        )
        if not ok:
            return Response(result, status=status_code)
        out = VentaDetailSerializer(result, context=self.get_serializer_context())
        return Response(out.data, status=status.HTTP_200_OK)

    @action(
        detail=True,
        methods=["post"],
        url_path="abonar",
        permission_classes=[IsAdminOrReadOnly],
    )
    def abonar(self, request, uuid=None):
        """
        Auditoria 2026-11-01 (AUDITORIA_DOMINIOS_FACTURACION.md, opcion C): Ventas es la
        UNICA duena del proceso de pago de sus facturas -- este es el punto de entrada real
        (antes vivia en Facturas). Registra un abono sobre la Factura vinculada a esta Venta.

        POST /api/v1/ventas/{uuid}/abonar/
        Body: {"monto": "400.00", "observaciones": "..."}
        """
        venta = self.get_object()
        monto = request.data.get("monto")
        if monto in (None, ""):
            return Response(
                {"error": "missing_param", "detail": "El campo 'monto' es obligatorio."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        ok, result, status_code = self.service_registrar_abono(
            venta, monto, (request.data.get("observaciones") or "").strip()
        )
        if not ok:
            return Response(result, status=status_code)
        out = VentaDetailSerializer(result, context=self.get_serializer_context())
        return Response(out.data, status=status.HTTP_200_OK)

    @action(
        detail=True,
        methods=["post"],
        url_path="pagar-completamente",
        permission_classes=[IsAdminOrReadOnly],
    )
    def pagar_completamente(self, request, uuid=None):
        """Liquida el saldo restante de la Factura vinculada de una sola vez (monto =
        saldo actual, calculado en el servidor). Ver abonar()."""
        venta = self.get_object()
        ok, result, status_code = self.service_pagar_completamente(
            venta, (request.data.get("observaciones") or "").strip()
        )
        if not ok:
            return Response(result, status=status_code)
        out = VentaDetailSerializer(result, context=self.get_serializer_context())
        return Response(out.data, status=status.HTTP_200_OK)

    # ------------------------------------------------------------------
    # HTMX offcanvas renders
    # ------------------------------------------------------------------

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/crear",
    )
    def render_offcanvas_crear(self, request):
        from apps.clientes.models import Cliente
        from apps.ventas.services.selectors import ResolucionFacturacionSelector

        clientes_qs = (
            Cliente.objects.filter(activo=True)
            .only("id", "uuid", "razon_social", "numero_documento")
            .order_by("razon_social")
        )
        resoluciones_qs = ResolucionFacturacionSelector.get_vigentes()

        return Response(
            {
                "clientes": clientes_qs,
                "resoluciones": resoluciones_qs,
                "fecha_default": datetime.date.today().isoformat(),
            },
            template_name="ventas/offcanvas_crear_venta.html",
        )

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/editar",
    )
    def render_offcanvas_editar(self, request):
        """
        V-2 (2026-09-12): reutiliza el mismo template de "Crear" -- cliente
        y resolucion se bloquean en modo edicion (ver
        VentaBusinessService.actualizar_venta_borrador, que no los toca) y
        los items existentes se precargan via items_json (json_script) para
        que venta_editor.js los pinte en vez de arrancar con una fila vacia.
        """
        venta_uuid = request.query_params.get("uuid")
        venta = (
            Venta.objects.filter(uuid=venta_uuid)
            .select_related("cliente", "resolucion")
            .prefetch_related("items")
            .first()
        )
        items_json = [
            {
                "descripcion": item.descripcion,
                "cantidad": str(item.cantidad),
                "precio_unitario": str(item.precio_unitario),
                "porcentaje_iva": str(item.porcentaje_iva),
            }
            for item in (venta.items.all() if venta else [])
        ]
        return Response(
            {
                "venta": venta,
                "items_json": items_json,
                "fecha_default": str(venta.fecha_emision)
                if venta
                else datetime.date.today().isoformat(),
            },
            template_name="ventas/offcanvas_crear_venta.html",
        )

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/detalle",
    )
    def render_offcanvas_detalle(self, request):
        venta_uuid = request.query_params.get("uuid")
        venta = (
            Venta.objects.filter(uuid=venta_uuid)
            .select_related("cliente", "proyecto", "factura_asociada", "resolucion")
            .prefetch_related("items", "items__producto", "items__servicio")
            .first()
        )
        from apps.ventas.services.retenciones import VentaRetencionesService

        retenciones = VentaRetencionesService.totales(venta) if venta else None
        return Response(
            {"venta": venta, "retenciones": retenciones},
            template_name="ventas/offcanvas_detalle_venta.html",
        )

    # ------------------------------------------------------------------
    # PLAN_SINCRONIZACION_FACTURAS_VENTAS_FASES: sincronizar Facturas VENTA
    # (FE) sin Venta comercial vinculada.
    # ------------------------------------------------------------------

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/sincronizar",
    )
    def render_offcanvas_sincronizar(self, request):
        search = request.query_params.get("search")
        pendientes = self.service_listar_pendientes_sincronizacion(search=search)
        return Response(
            {"pendientes": pendientes, "total_pendientes": pendientes.count()},
            template_name="ventas/offcanvas_sincronizar_facturas.html",
        )

    @action(
        detail=True,
        methods=["delete"],
        url_path="eliminar-sincronizada",
        permission_classes=[IsAdminOrReadOnly],  # destructivo: solo ADMIN
    )
    def eliminar_sincronizada(self, request, uuid=None):
        """Elimina (hard delete) una Venta creada/vinculada por "Sincronizar
        y validar facturas" -- la Factura origen (SSoT fiscal) nunca se
        modifica; queda de nuevo disponible como pendiente de sincronizar."""
        venta = self.get_object()
        ok, result, status_code = self.service_eliminar_venta_sincronizada(str(venta.uuid))
        if not ok:
            return Response(result, status=status_code)
        return Response(result, status=status.HTTP_200_OK)

    @action(detail=False, methods=["post"], url_path="sincronizar-facturas")
    def sincronizar_facturas(self, request):
        """FASE 11: sincronizacion unitaria o masiva -- misma ruta para
        ambos casos, un solo elemento en `facturas` es el caso unitario."""
        factura_uuids = request.data.get("facturas")
        if not factura_uuids or not isinstance(factura_uuids, list):
            return Response(
                {"detail": "Debe indicar al menos una Factura (campo 'facturas', lista de UUID)."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        resultado = self.service_sincronizar_facturas(factura_uuids)
        return Response(resultado, status=status.HTTP_200_OK)


class ResolucionFacturacionViewSet(
    ResolucionFacturacionServiceMixin, ServiceErrorMixin, BaseModelViewSet
):
    queryset = ResolucionFacturacion.objects.none()
    serializer_class = ResolucionFacturacionSerializer
    pagination_class = StandardResultsSetPagination
    permission_classes = [
        IsOperadorOrAdminOrReadOnly
    ]  # OPERADOR crea y edita resoluciones; borrar: solo ADMIN
    parser_classes = [JSONParser, FormParser, MultiPartParser]
    renderer_classes = [JSONRenderer]
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ["fecha_resolucion", "vigente", "created_at"]
    ordering = ["-vigente", "-fecha_resolucion"]

    def get_queryset(self):
        if not hasattr(self, "action") or self.action is None:
            return ResolucionFacturacion.objects.none()
        if self.action == "list":
            return self.get_qs_list()
        return self.get_qs_detail()

    def get_object(self):
        uuid_val = self.kwargs.get(self.lookup_url_kwarg)
        obj = ResolucionFacturacion.objects.filter(uuid=uuid_val).first()
        if not obj:
            from rest_framework.exceptions import NotFound

            raise NotFound("ResolucionFacturacion no encontrada.")
        self.check_object_permissions(self.request, obj)
        return obj

    # ------------------------------------------------------------------
    # CRUD
    # ------------------------------------------------------------------

    def create(self, request, *args, **kwargs):
        # Validar antes del servicio: con el payload crudo, un campo faltante salia
        # como KeyError ({"detail": "'fecha_desde'"}).
        entrada = ResolucionFacturacionSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        ok, result, status_code = self.service_crear_resolucion(dict(entrada.validated_data))
        if not ok:
            return Response(result, status=status_code)
        out = ResolucionFacturacionSerializer(result, context=self.get_serializer_context())
        return Response(out.data, status=status.HTTP_201_CREATED)

    def partial_update(self, request, *args, **kwargs):
        resolucion = self.get_object()
        payload = request.data if isinstance(request.data, dict) else dict(request.data)
        ok, result, status_code = self.service_actualizar_resolucion(str(resolucion.uuid), payload)
        if not ok:
            return Response(result, status=status_code)
        out = ResolucionFacturacionSerializer(result, context=self.get_serializer_context())
        return Response(out.data, status=status.HTTP_200_OK)

    def update(self, request, *args, **kwargs):
        return self.partial_update(request, *args, **kwargs)

    def get_permissions(self):
        # Borrar una resolucion de facturacion es destructivo: solo ADMIN (crear/editar: tambien OPERADOR).
        if self.action == "destroy":
            return [IsAdminOrReadOnly()]
        return super().get_permissions()

    def destroy(self, request, *args, **kwargs):
        resolucion = self.get_object()
        ok, result, status_code = self.service_eliminar_resolucion(str(resolucion.uuid))
        if not ok:
            return Response(result, status=status_code)
        return Response(status=status.HTTP_204_NO_CONTENT)

    # ------------------------------------------------------------------
    # HTMX offcanvas renders
    # ------------------------------------------------------------------

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="panel",
    )
    def render_panel(self, request):
        resoluciones = (
            ResolucionFacturacion.objects.all()
            .only(
                "id",
                "uuid",
                "numero_resolucion",
                "prefijo",
                "tipo",
                "fecha_resolucion",
                "fecha_desde",
                "fecha_hasta",
                "rango_desde",
                "rango_hasta",
                "consecutivo_actual",
                "vigente",
            )
            .order_by("-vigente", "-fecha_resolucion")
        )
        return Response(
            {"resoluciones": resoluciones},
            template_name="ventas/panel_resoluciones.html",
        )

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/crear",
    )
    def render_offcanvas_crear(self, request):
        return Response(
            {},
            template_name="ventas/offcanvas_crear_resolucion.html",
        )

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/editar",
    )
    def render_offcanvas_editar(self, request):
        resolucion_uuid = request.query_params.get("uuid")
        resolucion = ResolucionFacturacion.objects.filter(uuid=resolucion_uuid).first()
        return Response(
            {"resolucion": resolucion},
            template_name="ventas/offcanvas_editar_resolucion.html",
        )
