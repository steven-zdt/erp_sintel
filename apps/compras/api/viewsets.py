import logging

from django.http import FileResponse
from django.shortcuts import get_object_or_404
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import filters, serializers, status
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response

from apps.compras.models import OrdenCompra, PlantillaOrdenCompra, RecepcionCompra
from apps.compras.services import (
    OrdenCompraBusinessService,
    OrdenCompraServiceMixin,
    PlantillaOrdenCompraServiceMixin,
    RecepcionCompraBusinessService,
    RecepcionCompraServiceMixin,
)
from apps.compras.services.control_costos_service import ControlCostosService
from apps.compras.services.plantilla_parametros import ESQUEMA, ReglasCompra, parametros_defecto
from apps.compras.services.soporte_proveedor_service import SoporteProveedorService
from apps.core.api.base import BaseModelViewSet
from apps.core.api.eliminacion import EliminacionEnCascadaMixin
from apps.core.api.mixins import FechaEnEjercicioMixin, ServiceErrorMixin
from apps.core.api.pagination import StandardResultsSetPagination
from apps.core.api.permissions import (
    IsAdminOrReadOnly,
    IsOperadorOrAdmin,
    IsOperadorOrAdminOrReadOnly,
)
from apps.core.api.renderers import SafeTemplateHTMLRenderer
from apps.core.datatable import ColumnFilter, ColumnFilterType, DataTableServer, DataTableSpec

from .serializers import (
    AsociarRequisicionesSerializer,
    CotizacionProveedorSerializer,
    OrdenCompraCreateUpdateSerializer,
    OrdenCompraDetailSerializer,
    OrdenCompraListSerializer,
    PlantillaOrdenCompraSerializer,
    RecepcionCompraCreateSerializer,
    RecepcionCompraDetailSerializer,
    RecepcionCompraListSerializer,
)

logger = logging.getLogger(__name__)


class OrdenCompraViewSet(
    EliminacionEnCascadaMixin,
    FechaEnEjercicioMixin,
    OrdenCompraServiceMixin,
    ServiceErrorMixin,
    BaseModelViewSet,
):
    """
    ViewSet para la gestion de Ordenes de Compra.

    La sede de una orden nueva la resuelve BaseServiceMixin._get_sede()
    (sesion o primera Sede); el alcance por sede/area del perfil
    (OrganizationalScope/HasOrganizationalScope) no existe en single-tenant.
    """

    campo_fecha_ejercicio = "fecha"

    queryset = OrdenCompra.objects.none()
    serializer_class = OrdenCompraDetailSerializer
    service_class = OrdenCompraBusinessService
    http_method_names = ["get", "post", "put", "patch", "delete", "head", "options"]

    pagination_class = StandardResultsSetPagination
    parser_classes = [JSONParser, FormParser, MultiPartParser]
    renderer_classes = [JSONRenderer]

    permission_classes = [
        IsOperadorOrAdminOrReadOnly
    ]  # OPERADOR crea ordenes; las aprueba el ADMIN

    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ["estado", "proveedor__numero_documento"]
    search_fields = ["consecutivo", "numero_documento", "proveedor__razon_social", "observaciones"]
    ordering_fields = ["fecha", "total", "created_at"]
    ordering = ["-fecha", "-consecutivo"]

    def get_queryset(self):
        """Usa el selector para obtener QuerySet optimizado."""
        if not hasattr(self, "action") or self.action is None:
            return OrdenCompra.objects.none()

        if self.action == "list":
            return self.get_qs_list()

        return self.get_qs_detail()

    @action(detail=False, methods=["post"], url_path="dt")
    def dt(self, request):
        """
        DataTables 3.x server-side (mismo patron ya validado en Ventas/
        Bancos/Facturas/Clientes/Proveedores -- ver
        docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md). Reemplaza
        OrdenCompraTable/OrdenCompraTableView (django-tables2, retirados).
        La gestion de plantillas tambien migro, ver
        PlantillaOrdenCompraViewSet.dt() mas abajo. base_qs reutiliza
        get_qs_list() (mismo queryset que "list").
        """
        base_qs = self.get_qs_list()

        spec = DataTableSpec(
            fields_map={
                0: "consecutivo",
                1: "fecha",
                2: "fecha_entrega",
                3: "proveedor__razon_social",
                5: "sede__nombre",
                6: "total",
                7: "estado",
            },
            search_fields=[
                "consecutivo",
                "numero_documento",
                "proveedor__razon_social",
                "observaciones",
            ],
            base_qs=base_qs,
            serializer=OrdenCompraListSerializer,
            column_filters={
                0: ColumnFilter("consecutivo", ColumnFilterType.ICONTAINS),
                1: ColumnFilter("fecha", ColumnFilterType.DATE_RANGE),
                3: ColumnFilter("proveedor__razon_social", ColumnFilterType.ICONTAINS),
                6: ColumnFilter("total", ColumnFilterType.NUMBER_RANGE),
                7: ColumnFilter("estado", ColumnFilterType.EXACT),
            },
        )
        return DataTableServer(spec).handle(request)

    def get_serializer_class(self):
        if self.action == "list":
            return OrdenCompraListSerializer
        if self.action in ["create", "update", "partial_update"]:
            return OrdenCompraCreateUpdateSerializer
        return OrdenCompraDetailSerializer

    def create(self, request, *args, **kwargs):
        """Crea una Orden de Compra usando Service Layer."""
        try:
            # WARNING: [SEC-M6] Solo nombres de campo, no valores (datos de proveedor/monto).
            _campos = (
                list(request.data.keys())
                if hasattr(request.data, "keys")
                else type(request.data).__name__
            )
            logger.info(f"[OrdenCompraViewSet:create] Campos recibidos: {_campos}")

            serializer = OrdenCompraCreateUpdateSerializer(
                data=request.data, context=self.get_serializer_context()
            )
            serializer.is_valid(raise_exception=True)

            validated_data = serializer.validated_data
            items_data = validated_data.pop("items")

            success, result, status_code = self.service_crear_orden_compra(
                validated_data, items_data
            )
            if not success:
                logger.warning(f"[OrdenCompraViewSet:create] Fallo creacion: {result}")
                return Response(result, status=status_code)

            out_serializer = OrdenCompraDetailSerializer(result)
            return Response(out_serializer.data, status=status.HTTP_201_CREATED)
        except ValidationError as e:
            # Hallazgo UI/UX (piloto Compras): serializer.is_valid(raise_exception=True)
            # caia en el except generico de abajo y devolvia 500 "error_interno" con el
            # traceback de Python expuesto, en vez de 400 con los errores de campo reales
            # (items vacios, fecha_entrega invalida). Viola CLAUDE.md ("no mostrar
            # ValidationError/Traceback al usuario final").
            return Response(e.detail, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error en OrdenCompraViewSet.create: {e}", exc_info=True)
            return Response(
                {"error": "error_interno", "message": str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    def update(self, request, *args, **kwargs):
        """Actualiza una Orden de Compra usando Service Layer."""
        try:
            instance = self.get_object()

            serializer = OrdenCompraCreateUpdateSerializer(
                data=request.data, context=self.get_serializer_context(), partial=True
            )
            serializer.is_valid(raise_exception=True)

            validated_data = serializer.validated_data
            items_data = validated_data.pop("items", None)

            success, result, status_code = self.service_actualizar_orden_compra(
                instance.uuid, validated_data, items_data
            )
            if not success:
                logger.warning(f"[OrdenCompraViewSet:update] Fallo actualizacion: {result}")
                return Response(result, status=status_code)

            out_serializer = OrdenCompraDetailSerializer(result)
            return Response(out_serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return self.handle_service_error(e)

    @action(detail=True, methods=["post"], url_path="cambiar-estado")
    def cambiar_estado(self, request, uuid=None):
        """Cambia el estado de una Orden de Compra."""
        try:
            nuevo_estado = request.data.get("estado")
            if not nuevo_estado:
                return Response(
                    {"detail": "Debe especificar el nuevo estado."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            success, result, status_code = self.service_cambiar_estado(uuid, nuevo_estado)
            if not success:
                return Response(result, status=status_code)

            out_serializer = OrdenCompraDetailSerializer(result)
            return Response(out_serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return self.handle_service_error(e)

    @action(detail=True, methods=["post"], url_path="vincular-factura")
    def vincular_factura(self, request, uuid=None):
        """FACTURAS-UI-CRONO-01: el usuario elige manualmente una Factura
        ya existente (modulo Facturas, naturaleza COMPRA) y la asocia a
        esta Orden de Compra -- nunca crea/emite una Factura nueva."""
        try:
            factura_uuid = request.data.get("factura_uuid")
            success, result, status_code = self.service_vincular_factura(uuid, factura_uuid)
            if not success:
                return Response(result, status=status_code)

            out_serializer = OrdenCompraDetailSerializer(result)
            return Response(out_serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return self.handle_service_error(e)

    @action(detail=True, methods=["post"], url_path="desvincular-factura")
    def desvincular_factura(self, request, uuid=None):
        """PLAN_VINCULAR_FACTURA_COMPRA_COMPRAS: elimina el vinculo con la
        Factura de compra asociada (nunca la Factura fiscal en si). Bloquea
        si ya hay pagos aplicados sobre la Cuenta por Pagar de esa Factura."""
        try:
            success, result, status_code = self.service_desvincular_factura(uuid)
            if not success:
                return Response(result, status=status_code)

            out_serializer = OrdenCompraDetailSerializer(result)
            return Response(out_serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return self.handle_service_error(e)

    @extend_schema(request=None, responses={200: dict})
    @action(
        detail=False,
        methods=["post"],
        url_path="sincronizar-facturas",
        permission_classes=[IsOperadorOrAdmin],
    )
    def sincronizar_facturas(self, request):
        """
        POST /api/v1/compras/sincronizar-facturas/ -- boton «Sincronizar con Facturas»: crea la CxP
        de las compras que no la tienen (vinculando antes al proveedor registrado despues) e informa
        cuantas facturas de compra siguen sin orden vinculada. No crea requisiciones ni ordenes.
        """
        from apps.compras.services.sincronizacion_facturas import SincronizacionComprasConFacturas

        return Response(SincronizacionComprasConFacturas.ejecutar())

    @action(
        detail=True,
        methods=["post"],
        url_path="registrar-pago",
        permission_classes=[IsAdminOrReadOnly],
    )
    def registrar_pago(self, request, uuid=None):
        """Pago rapido: marca como pagada por completo la obligacion por pagar de la orden
        (la misma que se ve en Cuentas por Pagar). Solo ADMIN."""
        try:
            success, result, status_code = self.service_registrar_pago(
                uuid, (request.data.get("observaciones") or "").strip()
            )
            if not success:
                return Response(result, status=status_code)
            return Response(OrdenCompraDetailSerializer(result).data, status=status.HTTP_200_OK)
        except Exception as e:
            return self.handle_service_error(e)

    @action(
        detail=True,
        methods=["post"],
        url_path="abonar",
        permission_classes=[IsAdminOrReadOnly],
    )
    def abonar(self, request, uuid=None):
        """
        Auditoria 2026-11-01 (AUDITORIA_DOMINIOS_FACTURACION.md, opcion C): Compras es la UNICA
        duena del proceso de pago de sus facturas -- abono parcial (monto propio, a diferencia
        de registrar-pago que siempre liquida el saldo completo) sobre la obligacion de esta
        orden. Solo ADMIN.

        POST /api/v1/compras/{uuid}/abonar/
        Body: {"monto": "400.00", "observaciones": "..."}
        """
        monto = request.data.get("monto")
        if monto in (None, ""):
            return Response(
                {"error": "missing_param", "detail": "El campo 'monto' es obligatorio."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            success, result, status_code = self.service_abonar(
                uuid, monto, (request.data.get("observaciones") or "").strip()
            )
            if not success:
                return Response(result, status=status_code)
            return Response(OrdenCompraDetailSerializer(result).data, status=status.HTTP_200_OK)
        except Exception as e:
            return self.handle_service_error(e)

    @extend_schema(
        methods=["post"],
        request={"multipart/form-data": CotizacionProveedorSerializer},
        responses=OrdenCompraDetailSerializer,
    )
    @extend_schema(methods=["get"], responses={(200, "application/pdf"): bytes})
    @action(detail=True, methods=["get", "post"], url_path="cotizacion-proveedor")
    def cotizacion_proveedor(self, request, uuid=None):
        """GET descarga el PDF de la cotizacion del proveedor; POST lo guarda junto con el costo real."""
        try:
            orden = self.get_object()
            if request.method == "GET":
                if not orden.cotizacion_proveedor_pdf:
                    return Response({"error": "sin_archivo"}, status=status.HTTP_404_NOT_FOUND)
                return FileResponse(
                    orden.cotizacion_proveedor_pdf.open("rb"),
                    content_type="application/pdf",
                    filename=f"cotizacion-proveedor-{orden.numero_documento}.pdf",
                )
            entrada = CotizacionProveedorSerializer(data=request.data)
            entrada.is_valid(raise_exception=True)
            ok, resultado, codigo = SoporteProveedorService.registrar(
                orden, **entrada.validated_data
            )
            if not ok:
                return Response(resultado, status=codigo)
            return Response(OrdenCompraDetailSerializer(resultado).data, status=codigo)
        except Exception as e:
            return self.handle_service_error(e)

    @action(detail=True, methods=["post"], url_path="vincular-requisicion")
    def vincular_requisicion(self, request, uuid=None):
        """Vincula manualmente una Solicitud de Compra existente (con saldo
        disponible) a esta Orden de Compra ya creada."""
        try:
            requisicion_uuid = request.data.get("requisicion_uuid")
            success, result, status_code = self.service_vincular_requisicion(uuid, requisicion_uuid)
            if not success:
                return Response(result, status=status_code)

            out_serializer = OrdenCompraDetailSerializer(result)
            return Response(out_serializer.data, status=status.HTTP_201_CREATED)
        except Exception as e:
            return self.handle_service_error(e)

    @extend_schema(
        request=AsociarRequisicionesSerializer, responses={201: OrdenCompraDetailSerializer}
    )
    @action(detail=True, methods=["post"], url_path="asociar-requisiciones")
    def asociar_requisiciones(self, request, uuid=None):
        """Vincula una o varias solicitudes de compra a la orden; si una falla no queda ninguna."""
        try:
            entrada = AsociarRequisicionesSerializer(data=request.data)
            entrada.is_valid(raise_exception=True)
            ok, result, status_code = self.service_vincular_requisiciones(
                uuid, entrada.validated_data["requisiciones"]
            )
            if not ok:
                return Response(result, status=status_code)
            return Response(OrdenCompraDetailSerializer(result).data, status=status_code)
        except Exception as e:
            return self.handle_service_error(e)

    @action(detail=True, methods=["post"], url_path="desvincular-requisicion")
    def desvincular_requisicion(self, request, uuid=None):
        """Elimina el vinculo con una Requisicion (nunca la Solicitud de Compra en
        si). Bloqueado si la Orden ya no esta en Borrador/Pendiente, o si
        seria la ultima requisicion vinculada."""
        try:
            requisicion_uuid = request.data.get("requisicion_uuid")
            success, result, status_code = self.service_desvincular_requisicion(
                uuid, requisicion_uuid
            )
            if not success:
                return Response(result, status=status_code)

            out_serializer = OrdenCompraDetailSerializer(result)
            return Response(out_serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return self.handle_service_error(e)

    @action(detail=False, methods=["get"], url_path="siguiente-consecutivo")
    def siguiente_consecutivo(self, request):
        """Obtiene el siguiente consecutivo."""
        try:
            consecutivo = self.service_get_siguiente_consecutivo()
            return Response({"siguiente_consecutivo": consecutivo}, status=status.HTTP_200_OK)
        except Exception as e:
            return self.handle_service_error(e)

    # --- Acciones de Renderizado (UI/HTMX) ---

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/crear",
    )
    def render_offcanvas_crear(self, request):
        """Renderiza offcanvas para crear."""
        import datetime

        from apps.compras.models import PlantillaOrdenCompra
        from apps.compras.services.selectors import PlantillaOrdenCompraSelector

        fecha_default = datetime.date.today().isoformat()

        # Consultamos las plantillas vigentes, solo las de tipo
        # Orden de Compra (Fase A: una misma tabla ahora sirve ambos tipos).
        plantillas = PlantillaOrdenCompraSelector.get_list(
            vigente_only=True,
            tipo_documento=PlantillaOrdenCompra.TipoDocumento.ORDEN_COMPRA,
        )

        context = {
            "offcanvas_id": "offcanvas-compra-crear",
            "mode": "create",
            "plantillas": plantillas,
            "fecha_default": fecha_default,
        }
        return Response(context, template_name="compras/offcanvas_crear_compras.html")

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/editar",
    )
    def render_offcanvas_editar(self, request):
        """Renderiza offcanvas para editar."""
        uuid_val = request.query_params.get("uuid") or request.query_params.get("id")
        if not uuid_val:
            return Response({"error": "ID requerido"}, status=status.HTTP_400_BAD_REQUEST)

        instance = get_object_or_404(OrdenCompra, uuid=uuid_val)
        self.check_object_permissions(request, instance)

        context = {
            "instance": instance,
            "offcanvas_id": "offcanvas-compra-editar",
            "mode": "edit",
        }
        return Response(context, template_name="compras/offcanvas_editar_compras.html")

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/detalle",
    )
    def render_offcanvas_detalle(self, request):
        """Renderiza offcanvas de detalle."""
        uuid_val = request.query_params.get("uuid") or request.query_params.get("id")
        if not uuid_val:
            return Response({"error": "ID requerido"}, status=status.HTTP_400_BAD_REQUEST)

        instance = get_object_or_404(OrdenCompra, uuid=uuid_val)
        self.check_object_permissions(request, instance)
        return Response(
            {
                "instance": instance,
                "offcanvas_id": "offcanvas-compra-detalle",
                "control": ControlCostosService.evaluar(instance),
                "comparativo": SoporteProveedorService.comparativo(instance),
            },
            template_name="compras/offcanvas_detalle_compras.html",
        )


class PlantillaOrdenCompraViewSet(
    EliminacionEnCascadaMixin,
    PlantillaOrdenCompraServiceMixin,
    ServiceErrorMixin,
    BaseModelViewSet,
):
    """
    ViewSet para la gestion de Plantillas de Orden de Compra.
    """

    queryset = PlantillaOrdenCompra.objects.none()
    serializer_class = PlantillaOrdenCompraSerializer
    pagination_class = StandardResultsSetPagination
    permission_classes = [IsAdminOrReadOnly]
    parser_classes = [JSONParser, FormParser, MultiPartParser]
    renderer_classes = [JSONRenderer]
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ["nombre", "vigente", "created_at"]
    ordering = ["-vigente", "-created_at"]

    def get_queryset(self):
        if not hasattr(self, "action") or self.action is None:
            return PlantillaOrdenCompra.objects.none()

        vigente_only = self.request.query_params.get("vigente") == "true"
        if self.action == "list":
            return self.get_qs_list(vigente_only=vigente_only)

        uuid_val = self.kwargs.get(self.lookup_url_kwarg)
        return self.get_qs_detail(uuid_val)

    @action(detail=False, methods=["post"], url_path="dt")
    def dt(self, request):
        """
        DataTables 3.x server-side (mismo patron ya validado en Ventas/
        Bancos/Facturas/Clientes/Proveedores/Compras -- ver
        docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md). Reemplaza
        PlantillaOrdenCompraTable/PlantillaOrdenCompraTableView
        (django-tables2, retirados). base_qs reutiliza get_qs_list(
        vigente_only=False) -- misma vista "TODAS las plantillas" (CO-1) que
        ya usaba PlantillaOrdenCompraTableView, no la variante vigente_only=True
        que usa el dropdown de "Nueva Orden".
        """
        base_qs = self.get_qs_list(vigente_only=False)

        spec = DataTableSpec(
            fields_map={
                0: "nombre",
                1: "tipo_documento",
                2: "prefijo",
                4: "consecutivo_actual",
                5: "vigente",
            },
            search_fields=["nombre", "prefijo"],
            base_qs=base_qs,
            serializer=PlantillaOrdenCompraSerializer,
            column_filters={
                0: ColumnFilter("nombre", ColumnFilterType.ICONTAINS),
                1: ColumnFilter("tipo_documento", ColumnFilterType.EXACT),
                2: ColumnFilter("prefijo", ColumnFilterType.ICONTAINS),
                5: ColumnFilter("vigente", ColumnFilterType.EXACT),
            },
        )
        return DataTableServer(spec).handle(request)

    def get_object(self):
        uuid_val = self.kwargs.get(self.lookup_url_kwarg)
        obj = PlantillaOrdenCompra.objects.filter(uuid=uuid_val).first()
        if not obj:
            from rest_framework.exceptions import NotFound

            raise NotFound("Plantilla no encontrada.")
        self.check_object_permissions(self.request, obj)
        return obj

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        plantilla = self.service_crear_plantilla(serializer.validated_data)
        out = self.get_serializer(plantilla)
        return Response(out.data, status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        uuid_val = self.kwargs.get(self.lookup_url_kwarg)
        serializer = self.get_serializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        plantilla = self.service_actualizar_plantilla(uuid_val, serializer.validated_data)
        out = self.get_serializer(plantilla)
        return Response(out.data, status=status.HTTP_200_OK)

    @extend_schema(
        responses=inline_serializer(
            "EsquemaGobernanzaCompras",
            {
                "esquema": serializers.ListField(child=serializers.DictField()),
                "defecto": serializers.DictField(),
            },
        )
    )
    @action(detail=False, methods=["get"], url_path="esquema")
    def esquema(self, request):
        """Campos de gobernanza editables (etiquetas, unidades) y sus valores por defecto: la
        pantalla arma el formulario a partir de esto."""
        return Response({"esquema": ESQUEMA, "defecto": parametros_defecto()})

    @extend_schema(request=None, responses=PlantillaOrdenCompraSerializer)
    @action(detail=True, methods=["post"], url_path="por-defecto")
    def por_defecto(self, request, uuid=None):
        """La deja como la plantilla preseleccionada de su tipo de documento."""
        plantilla = self.get_object()
        plantilla = self.service_actualizar_plantilla(str(plantilla.uuid), {"por_defecto": True})
        return Response(self.get_serializer(plantilla).data, status=status.HTTP_200_OK)

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/crear",
    )
    def render_offcanvas_crear(self, request):
        return Response(
            {"offcanvas_id": "offcanvas-compras-plantilla-crear"},
            template_name="compras/offcanvas_crear_plantilla.html",
        )

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/editar",
    )
    def render_offcanvas_editar(self, request):
        """CO-1 (2026-09-12): reutiliza el mismo template de "Crear" en modo
        edicion (mismo patron ya usado en Ventas para V-2)."""
        plantilla_uuid = request.query_params.get("uuid")
        plantilla = None
        if plantilla_uuid:
            plantilla = PlantillaOrdenCompra.objects.filter(uuid=plantilla_uuid).first()
        return Response(
            {
                "offcanvas_id": "offcanvas-compras-plantilla-crear",
                "plantilla": plantilla,
                "parametros": ReglasCompra(plantilla.parametros if plantilla else None).datos,
            },
            template_name="compras/offcanvas_crear_plantilla.html",
        )


class RecepcionCompraViewSet(
    EliminacionEnCascadaMixin,
    FechaEnEjercicioMixin,
    RecepcionCompraServiceMixin,
    ServiceErrorMixin,
    BaseModelViewSet,
):
    """
    ViewSet para Recepcion de Compras (F21): OrdenCompra -> RecepcionCompra ->
    MovimientoInventario. Solo API (sin renderizado de offcanvas HTMX -
    reduccion de alcance documentada en documentacion/F21_RECEPCION_INVENTARIO.md,
    consistente con la decision de no construir frontend nuevo en esta fase).
    """

    campo_fecha_ejercicio = "fecha"

    queryset = RecepcionCompra.objects.none()
    serializer_class = RecepcionCompraDetailSerializer
    service_class = RecepcionCompraBusinessService
    http_method_names = ["get", "post", "delete", "head", "options"]

    pagination_class = StandardResultsSetPagination
    parser_classes = [JSONParser, FormParser, MultiPartParser]
    renderer_classes = [JSONRenderer]

    permission_classes = [IsAdminOrReadOnly]

    filter_backends = [DjangoFilterBackend, filters.OrderingFilter]
    filterset_fields = ["estado"]
    ordering_fields = ["fecha", "created_at"]
    ordering = ["-fecha", "-id"]

    def get_queryset(self):
        if not hasattr(self, "action") or self.action is None:
            return RecepcionCompra.objects.none()
        if self.action == "list":
            orden_uuid = self.request.query_params.get("orden_compra")
            estado = self.request.query_params.get("estado")
            return self.get_qs_list(orden_compra_uuid=orden_uuid, estado=estado)
        uuid_val = self.kwargs.get(self.lookup_url_kwarg or self.lookup_field)
        return self.get_qs_detail(uuid_val)

    def get_serializer_class(self):
        if self.action == "list":
            return RecepcionCompraListSerializer
        if self.action == "create":
            return RecepcionCompraCreateSerializer
        return RecepcionCompraDetailSerializer

    def create(self, request, *args, **kwargs):
        """Crea una RecepcionCompra en BORRADOR (sin efecto en stock todavia)."""
        try:
            serializer = RecepcionCompraCreateSerializer(
                data=request.data, context=self.get_serializer_context()
            )
            serializer.is_valid(raise_exception=True)

            validated_data = serializer.validated_data
            items_data = validated_data.pop("items")

            success, result, status_code = self.service_crear_recepcion(validated_data, items_data)
            if not success:
                logger.warning(f"[RecepcionCompraViewSet:create] Fallo creacion: {result}")
                return Response(result, status=status_code)

            out_serializer = RecepcionCompraDetailSerializer(result)
            return Response(out_serializer.data, status=status.HTTP_201_CREATED)
        except Exception as e:
            return self.handle_service_error(e)

    @action(detail=True, methods=["post"], url_path="confirmar")
    def confirmar(self, request, uuid=None):
        """Confirma la recepcion: genera MovimientoInventario y actualiza la orden."""
        try:
            success, result, status_code = self.service_confirmar_recepcion(uuid)
            if not success:
                return Response(result, status=status_code)
            out_serializer = RecepcionCompraDetailSerializer(result)
            return Response(out_serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return self.handle_service_error(e)

    @action(detail=True, methods=["post"], url_path="anular")
    def anular(self, request, uuid=None):
        """Anula una recepcion en Borrador (sin efecto en stock aun)."""
        try:
            success, result, status_code = self.service_anular_recepcion(uuid)
            if not success:
                return Response(result, status=status_code)
            out_serializer = RecepcionCompraDetailSerializer(result)
            return Response(out_serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return self.handle_service_error(e)
