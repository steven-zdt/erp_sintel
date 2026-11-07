import re

from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.db import IntegrityError
from django.db.models import F, Q
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import SAFE_METHODS
from rest_framework.renderers import JSONRenderer
from rest_framework.request import Request
from rest_framework.response import Response

from apps.core.api.base import BaseModelViewSet
from apps.core.api.mixins import FechaEnEjercicioMixin
from apps.core.api.pagination import StandardResultsSetPagination
from apps.core.api.permissions import (
    IsAdminOrReadOnly,
    IsAdminRole,
    IsOperadorOrAdminOrReadOnly,
    get_rol,
)
from apps.core.api.renderers import SafeTemplateHTMLRenderer
from apps.core.datatable import ColumnFilter, ColumnFilterType, DataTableServer, DataTableSpec

# SINTEL v3.5: Refactorizacion Service Layer (Tri-Part)
# PROHIBIDO IMPORTAR MODELOS directamente en ViewSets.
# Toda consulta de base de datos DEBE pasar por el Service Layer.
from apps.inventario import services as inv_services

# Nuevos Serializers
from .serializers import (
    ActivoFijoDetailSerializer,
    ActivoFijoListSerializer,
    CargaMasivaInventarioSerializer,
    CategoriaItemDetailSerializer,
    CategoriaItemListSerializer,
    HistorialServicioSerializer,
    MovimientoInventarioListSerializer,
    MovimientoInventarioSerializer,
    MovimientoUnificadoListSerializer,
    ProductoDetailSerializer,
    ProductoListSerializer,
    ServicioDetailSerializer,
    ServicioListSerializer,
    StockResponseSerializer,
    TrasladoInventarioCreateSerializer,
    TrasladoInventarioDetailSerializer,
    TrasladoInventarioListSerializer,
)


class BaseViewSet(BaseModelViewSet):
    """
    v2.60: ViewSet base para inventario usando GenericViewSet con mixins especificos.

    SINTEL v2.60: Sincronizacion Arquitectonica
    - GenericViewSet: Base flexible con mixins especificos (List, Retrieve, Create, Update, Destroy)
    - ENFORCED MODE: Validacion de permisos para mutaciones
    - Formato DRF {count, results}: Garantizado en list() para Tabulator Factory
    """

    permission_classes = [IsAdminOrReadOnly]
    parser_classes = [JSONParser, FormParser, MultiPartParser]
    renderer_classes = [JSONRenderer]
    pagination_class = StandardResultsSetPagination
    # Acciones que tambien puede hacer un OPERADOR (decision del usuario 2026-10-24); el resto es solo ADMIN.
    acciones_operador: tuple = ()

    def get_permissions(self):
        if self.action in self.acciones_operador:
            return [IsOperadorOrAdminOrReadOnly()]
        return super().get_permissions()

    def _check_enforced_mode(self, request):
        """
        v2.60: Verifica si el usuario tiene permisos para mutaciones (ENFORCED MODE).
        """
        user = request.user
        if not (user and user.is_authenticated):
            return False, "Usuario no autenticado."

        if request.method in SAFE_METHODS:
            return True, None

        if IsAdminRole().has_permission(request, self):
            return True, None
        if get_rol(user) == "OPERADOR" and self.action in self.acciones_operador:
            return True, None

        return False, "Solo usuarios ADMIN pueden crear/editar/eliminar."

    def list(self, request, *args, **kwargs):
        """
        v2.60: Listado paginado con formato DRF {count, results} para Tabulator Factory.
        Garantiza que siempre retorne el formato estandar DRF compatible con Tabulator Factory.
        """
        queryset = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(queryset)

        if page is not None:
            serializer = self.get_serializer(page, many=True)
            return self.get_paginated_response(serializer.data)

        # Si no hay paginacion, retornar formato compatible
        serializer = self.get_serializer(queryset, many=True)
        return Response(
            {
                "count": len(serializer.data),
                "next": None,
                "previous": None,
                "results": serializer.data,
            }
        )

    # --- Overrides para Enforced Mode ---
    def create(self, request: Request, *args, **kwargs) -> Response:
        ok, reason = self._check_enforced_mode(request)
        if not ok:
            return Response({"detail": reason}, status=status.HTTP_405_METHOD_NOT_ALLOWED)
        return super().create(request, *args, **kwargs)

    def update(self, request: Request, *args, **kwargs) -> Response:
        ok, reason = self._check_enforced_mode(request)
        if not ok:
            return Response({"detail": reason}, status=status.HTTP_405_METHOD_NOT_ALLOWED)
        return super().update(request, *args, **kwargs)

    def destroy(self, request: Request, *args, **kwargs) -> Response:
        ok, reason = self._check_enforced_mode(request)
        if not ok:
            return Response({"detail": reason}, status=status.HTTP_405_METHOD_NOT_ALLOWED)
        return super().destroy(request, *args, **kwargs)


class CategoriaItemViewSet(BaseViewSet, inv_services.CategoriaItemServiceMixin):
    """
    v2.61: ViewSet para CATEGORIAS de Inventario con Inyeccion de Servicio.
    """

    def get_serializer_class(self):
        if self.action == "list":
            return CategoriaItemListSerializer
        return CategoriaItemDetailSerializer

    def get_queryset(self):
        search = self.request.query_params.get("search", None)
        return inv_services.CategoriaItemSelector.get_list(search=search).order_by("nombre")

    def get_object(self):
        try:
            return inv_services.CategoriaItemSelector.get_detail(
                categoria_uuid=self.kwargs[self.lookup_url_kwarg],
            )
        except ObjectDoesNotExist as exc:
            # Mismo bug ya identificado en MovimientoInventarioViewSet
            # (OSF Fase F13): un DoesNotExist sin envolver se propagaba como
            # 500 en vez de 404. Se propaga el mismo fix aqui (Batch 2, mision
            # UI/UX) -- nunca se habia aplicado a este ViewSet.
            raise NotFound("Categoria no encontrada.") from exc

    def destroy(self, request, *args, **kwargs):
        """
        Garantiza que la logica de borrado (set null) viva en el Service Layer.
        """
        ok, reason = self._check_enforced_mode(request)
        if not ok:
            return Response({"detail": reason}, status=status.HTTP_405_METHOD_NOT_ALLOWED)

        instance = self.get_object()
        self.service_categoria_destroy(instance)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=["get"], url_path="resumen")
    def resumen(self, request, uuid=None):
        """
        v2.40: Retorna un resumen con el conteo de productos/servicios/activos asociados a esta categoria.
        """
        instance = self.get_object()
        resumen = self.service_categoria_get_resumen(instance)
        return Response(resumen)

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="gestor-offcanvas",
    )
    def gestor_offcanvas(self, request):
        """
        v2.60: Devuelve el HTML del formulario de categoria para HTMX Offcanvas via Servicio.
        """
        id_instancia = request.query_params.get("id")
        context = self.service_categoria_get_offcanvas_context(id_instancia)
        return Response(context, template_name="inventario/offcanvas_categoria.html")


def _filtrar_por_estado_de_stock(qs, estado):
    """Filtra productos ACTIVOS segun su stock frente al minimo (las mismas reglas de las tarjetas).

    `sin` (agotados), `bajo` (queda algo pero en o por debajo del minimo) y `ok` (sobre el minimo).
    Cualquier otro valor deja el queryset intacto.
    """
    condiciones = {
        "sin": Q(stock_actual__lte=0),
        "bajo": Q(stock_actual__gt=0, stock_actual__lte=F("stock_minimo")),
        "ok": Q(stock_actual__gt=F("stock_minimo")),
    }
    condicion = condiciones.get((estado or "").strip().lower())
    if condicion is None:
        return qs
    return qs.filter(condicion, activo=True)


class ProductoViewSet(BaseViewSet, inv_services.ProductoServiceMixin):
    """
    WARNING: v2.61: ViewSet para PRODUCTOS con Inyección de Servicio.
    """

    acciones_operador = (
        "create",
        "update",
        "partial_update",
    )  # el OPERADOR registra y edita productos

    def get_serializer_class(self):
        if self.action == "list":
            return ProductoListSerializer
        return ProductoDetailSerializer

    def get_queryset(self):
        search = self.request.query_params.get("search", None)
        return inv_services.ProductoSelector.get_list(search=search).order_by("nombre")

    @action(detail=False, methods=["post"], url_path="dt")
    def dt(self, request):
        """
        DataTables 3.x server-side (mismo patron ya validado en Ventas/
        Bancos/Facturas/Clientes/Proveedores/Compras/Gastos/Empleados/
        Proyectos -- ver docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md).
        Reemplaza ProductoTable/ProductoTableView (django-tables2, retirados)
        para el listado principal. Categoria/Servicio/ActivoFijo NO migradas
        en esta pasada. Nota: el campo JSON "id" de ProductoListSerializer
        es en realidad el UUID (source='uuid') -- "pk" es el id entero.
        """
        base_qs = inv_services.ProductoSelector.get_list()
        # Filtro de las tarjetas ("Sin existencias", "Stock bajo", "En orden"): compara el stock
        # con el minimo del propio producto, asi que no es un filtro por columna y viaja en la URL.
        base_qs = _filtrar_por_estado_de_stock(base_qs, request.query_params.get("stock"))

        spec = DataTableSpec(
            fields_map={0: "nombre", 1: "stock_actual", 2: "precio_venta", 3: "activo"},
            search_fields=["codigo", "nombre", "categoria__nombre"],
            base_qs=base_qs,
            serializer=ProductoListSerializer,
            column_filters={
                0: ColumnFilter("nombre", ColumnFilterType.ICONTAINS),
                1: ColumnFilter("stock_actual", ColumnFilterType.NUMBER_RANGE),
                2: ColumnFilter("precio_venta", ColumnFilterType.NUMBER_RANGE),
                3: ColumnFilter("activo", ColumnFilterType.EXACT),
            },
        )
        return DataTableServer(spec).handle(request)

    def get_object(self):
        try:
            return inv_services.ProductoSelector.get_detail(
                producto_uuid=self.kwargs[self.lookup_url_kwarg],
            )
        except ObjectDoesNotExist as exc:
            # Mismo bug ya identificado en MovimientoInventarioViewSet
            # (OSF Fase F13): un DoesNotExist sin envolver se propagaba como
            # 500 en vez de 404. Se propaga el mismo fix aqui (Batch 2, mision
            # UI/UX) -- confirmado con test real (GET a UUID inexistente
            # devolvia 500 "INTERNAL_SERVER_ERROR" en vez de 404).
            raise NotFound("Producto no encontrado.") from exc

    def create(self, request: Request, *args, **kwargs) -> Response:
        """
        WARNING: v2.61.3: Sobrescribe create() para manejar IntegrityError (código duplicado)
        """
        ok, reason = self._check_enforced_mode(request)
        if not ok:
            return Response({"detail": reason}, status=status.HTTP_405_METHOD_NOT_ALLOWED)

        try:
            return super().create(request, *args, **kwargs)
        except Exception as e:
            # Capturar IntegrityError por código duplicado
            if isinstance(e, IntegrityError):
                error_msg = str(e)
                # Buscar el código duplicado en el mensaje de error
                codigo_match = re.search(r"Key \(codigo\)=\(([^)]+)\)", error_msg)
                if codigo_match:
                    codigo = codigo_match.group(1)
                    return Response(
                        {
                            "error": "duplicate_code",
                            "message": f"Ya existe un producto con el código '{codigo}'. Por favor, use un código diferente.",
                            "detail": f"El código '{codigo}' ya está en uso.",
                        },
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                else:
                    # IntegrityError genérico
                    return Response(
                        {
                            "error": "integrity_error",
                            "message": "Error de integridad: El producto no puede ser creado. Verifique que los datos sean únicos.",
                            "detail": "Violación de restricción de integridad en la base de datos.",
                        },
                        status=status.HTTP_400_BAD_REQUEST,
                    )

            # Re-lanzar otros errores para que DRF los maneje normalmente
            raise

    @action(detail=True, methods=["get"], url_path="stock")
    def stock(self, request, uuid=None):
        """
        Retorna solo el stock actual de un producto.

        WARNING: PERFORMANCE BIBLE: Solo campos necesarios (id, nombre, stock_actual)
        """
        # WARNING: CRÍTICO: Solo obtener campos necesarios - evitar get_object() que trae todos los campos
        pk = self.kwargs.get(self.lookup_url_kwarg)
        producto = self.service_producto_get_stock(pk)

        serializer = StockResponseSerializer(
            {
                "id": producto.uuid,
                "pk": producto.id,
                "nombre": producto.nombre,
                "stock_actual": producto.stock_actual,
            }
        )
        return Response(serializer.data)

    @action(detail=True, methods=["get"], url_path="kardex")
    def kardex(self, request, uuid=None):
        """
        WARNING: v2.40: Endpoint para obtener el historial de movimientos (Kardex) de un producto específico.
        Retorna todos los movimientos de inventario asociados al producto ordenados por fecha descendente.

        WARNING: PERFORMANCE BIBLE:
        - Usa select_related('producto') para evitar N+1
        - Solo campos necesarios para serializer (MOVIMIENTO_LIST_FIELDS)
        - Producto solo campos necesarios (id, codigo, nombre, stock_actual)
        """
        from apps.inventario.api.serializers import MovimientoInventarioListSerializer

        pk = self.kwargs.get(self.lookup_url_kwarg)
        producto, movimientos = self.service_producto_get_kardex(pk)

        # Usar serializer optimizado para listas
        serializer = MovimientoInventarioListSerializer(movimientos, many=True)

        return Response(
            {
                "producto": {
                    "id": producto.id,
                    "uuid": str(producto.uuid),
                    "codigo": producto.codigo,
                    "nombre": producto.nombre,
                    "stock_actual": producto.stock_actual,
                },
                "movimientos": serializer.data,
            }
        )

    @action(detail=False, methods=["post"], url_path="ingesta-masiva")
    def ingesta_masiva(self, request):
        """Materializa productos desde una lista de DTOs validados."""
        ok, reason = self._check_enforced_mode(request)
        if not ok:
            return Response({"detail": reason}, status=status.HTTP_405_METHOD_NOT_ALLOWED)

        serializer = CargaMasivaInventarioSerializer(
            data=request.data, context=self.get_serializer_context()
        )
        serializer.is_valid(raise_exception=True)
        resultado = inv_services.IngestaService.materializar_carga_masiva_productos(
            serializer.validated_data["items"],
            usuario=request.user,
        )
        return Response(resultado, status=status.HTTP_200_OK)

    def destroy(self, request, *args, **kwargs):
        """
        WARNING: REGLA DE SEGURIDAD DE ELIMINACIÓN (Inactivar antes de Borrar):
        - No se puede eliminar un producto activo.
        - El producto debe estar inactivo (activo=False) antes de poder eliminarlo.
        - Al eliminar un producto, se eliminan automáticamente:
          * Todos sus movimientos de inventario (Kardex) - CASCADE
          * El stock se elimina junto con el producto (es parte del registro)

        WARNING: STANDALONE MODULE: Este módulo es independiente y no depende de otros módulos.

        Returns:
            400 Bad Request si el producto está activo
            204 No Content si se elimina exitosamente
        """
        ok, reason = self._check_enforced_mode(request)
        if not ok:
            return Response({"detail": reason}, status=status.HTTP_405_METHOD_NOT_ALLOWED)

        instance = self.get_object()

        # Validar que el producto no esté activo
        if instance.activo:
            return Response(
                {
                    "error": "active_record",
                    "message": "No se puede eliminar un ítem activo. Cámbielo a 'Inactivo' en el formulario de edición antes de intentar borrarlo.",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Mantener el ViewSet libre de queries directas a modelos; la eliminacion real
        # y el cascade del kardex permanecen delegados al ORM/model layer.
        stock_actual = instance.stock_actual or 0

        # Log informativo (opcional, para auditoria)
        import logging

        logger = logging.getLogger(__name__)
        logger.info(
            f"Eliminando producto {instance.id} ({instance.codigo} - {instance.nombre}). "
            f"Stock actual: {stock_actual}. "
            "Los movimientos de kardex asociados se eliminaran automaticamente (CASCADE)."
        )

        # CASCADE: Django eliminara automaticamente los movimientos al eliminar el producto
        # debido a on_delete=models.CASCADE en el modelo MovimientoInventario
        # El stock se elimina junto con el producto ya que es parte del registro
        return super().destroy(request, *args, **kwargs)

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="gestor-offcanvas",
    )
    def gestor_offcanvas(self, request):
        """
        v2.60: Devuelve el HTML del formulario de producto o ajuste de inventario para HTMX Offcanvas via Servicio.
        """
        id_instancia = request.query_params.get("id")
        tipo_formulario = request.query_params.get("tipo", "producto")
        context = self.service_producto_get_offcanvas_context(id_instancia, tipo_formulario)
        return Response(context, template_name="inventario/offcanvas_producto.html")


class ServicioViewSet(BaseViewSet, inv_services.ServicioServiceMixin):
    """
    v2.61: ViewSet para SERVICIOS con Inyeccion de Servicio.
    """

    def get_serializer_class(self):
        if self.action == "list":
            return ServicioListSerializer
        return ServicioDetailSerializer

    def get_queryset(self):
        search = self.request.query_params.get("search", None)
        return inv_services.ServicioSelector.get_list(search=search).order_by("nombre")

    def get_object(self):
        try:
            return inv_services.ServicioSelector.get_detail(
                servicio_uuid=self.kwargs[self.lookup_url_kwarg],
            )
        except ObjectDoesNotExist as exc:
            # Mismo bug ya identificado en MovimientoInventarioViewSet
            # (OSF Fase F13). Ver nota en ProductoViewSet.get_object().
            raise NotFound("Servicio no encontrado.") from exc

    def destroy(self, request, *args, **kwargs):
        """
        Delega la validacion de seguridad (inactivar antes de borrar) al Service Layer.
        """
        ok, reason = self._check_enforced_mode(request)
        if not ok:
            return Response({"detail": reason}, status=status.HTTP_405_METHOD_NOT_ALLOWED)

        instance = self.get_object()
        try:
            self.service_servicio_destroy(instance)
            return Response(status=status.HTTP_204_NO_CONTENT)
        except ValidationError as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=False, methods=["post"], url_path="dt")
    def dt(self, request):
        """
        DataTables 3.x server-side (mismo patron ya validado en Ventas/
        Bancos/Facturas/Clientes/Proveedores/Compras/Gastos/Empleados/
        Proyectos/Inventario -- ver
        docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md). Reemplaza
        ServicioTable/ServicioTableView (django-tables2, retirados).
        """
        base_qs = inv_services.ServicioSelector.get_list()

        spec = DataTableSpec(
            fields_map={
                0: "codigo",
                1: "nombre",
                2: "categoria__nombre",
                3: "precio_venta",
                4: "activo",
            },
            search_fields=["codigo", "nombre", "categoria__nombre"],
            base_qs=base_qs,
            serializer=ServicioListSerializer,
            column_filters={
                0: ColumnFilter("codigo", ColumnFilterType.ICONTAINS),
                1: ColumnFilter("nombre", ColumnFilterType.ICONTAINS),
                2: ColumnFilter("categoria__nombre", ColumnFilterType.ICONTAINS),
                3: ColumnFilter("precio_venta", ColumnFilterType.NUMBER_RANGE),
                4: ColumnFilter("activo", ColumnFilterType.EXACT),
            },
        )
        return DataTableServer(spec).handle(request)

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="gestor-offcanvas",
    )
    def gestor_offcanvas(self, request):
        """
        v2.60: Devuelve el HTML del formulario de servicio para HTMX Offcanvas via Servicio.
        """
        id_instancia = request.query_params.get("id")
        context = self.service_servicio_get_offcanvas_context(id_instancia)
        return Response(context, template_name="inventario/offcanvas_servicio.html")

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="historial-offcanvas",
    )
    def historial_offcanvas(self, request):
        """
        v2.60: Devuelve el HTML del formulario de historial de servicio para HTMX Offcanvas via Servicio.
        """
        context = self.service_servicio_get_historial_context()
        return Response(context, template_name="inventario/offcanvas_historial_servicio.html")


class ActivoFijoViewSet(BaseViewSet, inv_services.ActivoFijoServiceMixin):
    """
    v2.61: ViewSet para ACTIVOS FIJOS con Inyeccion de Servicio.
    """

    def get_serializer_class(self):
        if self.action == "list":
            return ActivoFijoListSerializer
        return ActivoFijoDetailSerializer

    def get_queryset(self):
        search = self.request.query_params.get("search", None)
        return inv_services.ActivoFijoSelector.get_list(search=search).order_by("nombre")

    def get_object(self):
        try:
            return inv_services.ActivoFijoSelector.get_detail(
                activo_uuid=self.kwargs[self.lookup_url_kwarg],
            )
        except ObjectDoesNotExist as exc:
            # Mismo bug ya identificado en MovimientoInventarioViewSet
            # (OSF Fase F13). Ver nota en ProductoViewSet.get_object().
            raise NotFound("Activo fijo no encontrado.") from exc

    def destroy(self, request, *args, **kwargs):
        """
        Delega la eliminacion al Service Layer.
        """
        ok, reason = self._check_enforced_mode(request)
        if not ok:
            return Response({"detail": reason}, status=status.HTTP_405_METHOD_NOT_ALLOWED)

        instance = self.get_object()
        try:
            self.service_activo_destroy(instance)
            return Response(status=status.HTTP_204_NO_CONTENT)
        except ValidationError as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=False, methods=["get"], url_path="list-all")
    def list_all(self, request):
        """
        v2.40: Endpoint optimizado para Client-Side DataTables via Servicio.
        """
        qs = self.service_activo_list_all()
        serializer = ActivoFijoListSerializer(qs, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)

    @action(detail=False, methods=["post"], url_path="dt")
    def dt(self, request):
        """
        DataTables 3.x server-side (mismo patron ya validado en Ventas/
        Bancos/Facturas/Clientes/Proveedores/Compras/Gastos/Empleados/
        Proyectos/Inventario -- ver
        docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md). Reemplaza
        ActivoFijoTable/ActivoFijoTableView (django-tables2, retirados). Los
        KPIs (total/valor libros/por estado) se extraen a ActivoFijoKpisView
        (mismo patron ya usado en Ventas/Compras/Gastos/Proyectos).
        """
        base_qs = inv_services.ActivoFijoSelector.get_list()

        spec = DataTableSpec(
            fields_map={0: "nombre", 1: "fecha_adquisicion", 2: "estado"},
            search_fields=["codigo", "nombre", "categoria__nombre", "ubicacion", "responsable"],
            base_qs=base_qs,
            serializer=ActivoFijoListSerializer,
            column_filters={
                0: ColumnFilter("nombre", ColumnFilterType.ICONTAINS),
                1: ColumnFilter("fecha_adquisicion", ColumnFilterType.DATE_RANGE),
                2: ColumnFilter("estado", ColumnFilterType.EXACT),
            },
        )
        return DataTableServer(spec).handle(request)

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="gestor-offcanvas",
    )
    def gestor_offcanvas(self, request):
        """
        v2.60: Devuelve el HTML del formulario de activo fijo para HTMX Offcanvas via Servicio.
        """
        id_instancia = request.query_params.get("id")
        context = self.service_activo_get_offcanvas_context(id_instancia)
        return Response(context, template_name="inventario/offcanvas_activo.html")


class MovimientoInventarioViewSet(
    FechaEnEjercicioMixin, BaseViewSet, inv_services.MovimientoServiceMixin
):
    """
    v2.61: ViewSet para KARDEX con Inyeccion de Servicio.
    """

    acciones_operador = (
        "create",
    )  # el OPERADOR registra movimientos manuales; editar y borrar: ADMIN

    def get_serializer_class(self):
        if self.action == "list":
            return MovimientoInventarioListSerializer
        return MovimientoInventarioSerializer

    def get_queryset(self):
        search = self.request.query_params.get("search", None)
        return inv_services.MovimientoInventarioSelector.get_list(search=search).order_by(
            "-created_at"
        )

    def get_object(self):
        try:
            return inv_services.MovimientoInventarioSelector.get_detail(
                movimiento_uuid=self.kwargs[self.lookup_url_kwarg],
            )
        except ObjectDoesNotExist as exc:
            # `.get()` sin envolver propagaria DoesNotExist como 500 en vez de 404.
            raise NotFound("Movimiento no encontrado.") from exc

    def list(self, request, *args, **kwargs):
        """
        GET /api/v1/inventario/movimientos/
        Lista paginada de movimientos de inventario (Tabulator).
        """
        queryset = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(queryset)

        if page is not None:
            serializer = self.get_serializer(page, many=True)
            return self.get_paginated_response(serializer.data)

        serializer = self.get_serializer(queryset, many=True)
        return Response(serializer.data)

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="gestor-offcanvas",
    )
    def gestor_offcanvas(self, request):
        """
        GET /api/v1/inventario/movimientos/gestor-offcanvas/?id={uuid}
        Devuelve el HTML del formulario de movimiento (crear o editar).
        """
        id_instancia = request.query_params.get("id")
        context = self.service_movimiento_get_offcanvas_context(id_instancia)
        return Response(context, template_name="inventario/offcanvas_movimiento.html")

    @action(detail=False, methods=["get"], url_path="timeline")
    def timeline(self, request):
        """
        GET /api/v1/inventario/movimientos/timeline/
        Ledger Universal: lista cronologica unificada de PRODUCTOS + ACTIVOS_FIJOS + SERVICIOS.
        Soporta paginacion remota Tabulator (?page, ?page_size) y busqueda (?search=).
        """
        search = request.query_params.get("search") or None
        modulo = request.query_params.get("modulo") or None
        data = inv_services.get_movimientos_timeline(search=search, modulo=modulo)

        page = self.paginate_queryset(data)
        if page is not None:
            serializer = MovimientoUnificadoListSerializer(page, many=True)
            return self.get_paginated_response(serializer.data)

        serializer = MovimientoUnificadoListSerializer(data, many=True)
        return Response(
            {
                "count": len(data),
                "next": None,
                "previous": None,
                "results": serializer.data,
            }
        )

    def perform_create(self, serializer):
        """
        v2.40: Crea movimiento y recalcula stock automaticamente usando Service Layer.
        """
        self.service_movimiento_perform_create(serializer)

    def partial_update(self, request, *args, **kwargs):
        # BUG DE SEGURIDAD REAL (2026-08-27): este metodo sobreescribe
        # BaseViewSet.update() (que si llama _check_enforced_mode antes de
        # delegar a super().update()) sin volver a aplicar el guard -- un
        # VISOR/OPERADOR podia editar cualquier movimiento de Kardex via
        # PATCH. Se conserva el chequeo explicito de rol aqui ademas de
        # IsAdminOrReadOnly (defensa en profundidad).
        ok, reason = self._check_enforced_mode(request)
        if not ok:
            return Response({"detail": reason}, status=status.HTTP_405_METHOD_NOT_ALLOWED)
        instance = self.get_object()
        serializer = self.get_serializer(instance, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        self.service_movimiento_perform_update(instance, serializer.validated_data)
        return Response(self.get_serializer(instance).data)

    def update(self, request, *args, **kwargs):
        kwargs["partial"] = True
        return self.partial_update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        # Mismo bug de seguridad que partial_update() arriba -- ver comentario.
        ok, reason = self._check_enforced_mode(request)
        if not ok:
            return Response({"detail": reason}, status=status.HTTP_405_METHOD_NOT_ALLOWED)
        instance = self.get_object()
        self.service_movimiento_perform_destroy(instance)
        return Response(status=status.HTTP_204_NO_CONTENT)


class HistorialServicioViewSet(BaseViewSet, inv_services.HistorialServiceMixin):
    """
    ViewSet para Historial de Servicios via Service Layer.
    """

    serializer_class = HistorialServicioSerializer
    parser_classes = [JSONParser, FormParser]

    def get_queryset(self):
        """
        v2.61: Usa QuerySet optimizado del Service Layer.
        """
        return self.service_historial_get_queryset()

    # Edicion deshabilitada a proposito: fuera del esquema para que Swagger no la ofrezca.
    @extend_schema(exclude=True)
    def update(self, request, *args, **kwargs):
        return Response(
            {"detail": "La edicion de historial de servicio no esta habilitada."},
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    @extend_schema(exclude=True)
    def partial_update(self, request, *args, **kwargs):
        return Response(
            {"detail": "La edicion de historial de servicio no esta habilitada."},
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    @action(detail=True, methods=["post"], url_path="vincular-proyecto")
    def vincular_proyecto(self, request, uuid=None):
        """POST /api/v1/inventario/historial-servicios/{uuid}/vincular-proyecto/"""
        import uuid as uuid_mod

        instance = self.get_object()
        proyecto_uuid_str = request.data.get("proyecto_uuid")
        proyecto_nombre = request.data.get("proyecto_nombre", "")

        if not proyecto_uuid_str:
            return Response(
                {"detail": "proyecto_uuid es requerido."}, status=status.HTTP_400_BAD_REQUEST
            )
        try:
            proyecto_uuid_val = uuid_mod.UUID(str(proyecto_uuid_str))
        except ValueError, AttributeError:
            return Response(
                {"detail": "proyecto_uuid invalido."}, status=status.HTTP_400_BAD_REQUEST
            )

        # DSV: el proyecto_uuid es una soft-reference (sin FK), pero debe
        # verificarse que existe antes de guardarlo — mismo
        # patron que ya aplica ProyectoViewSet.vincular_proyecto() del lado de
        # Proyectos (apps/proyectos/api/viewsets.py). Sin esto se podia
        # grabar un proyecto_uuid/proyecto_nombre arbitrario no verificado.

        from apps.proyectos.services.selectors import qs_detail as proyecto_qs_detail

        if proyecto_qs_detail(proyecto_uuid_val) is None:
            return Response(
                {"detail": "El proyecto especificado no existe."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        instance.proyecto_uuid = proyecto_uuid_val
        instance.proyecto_nombre = proyecto_nombre or ""
        instance.save(update_fields=["proyecto_uuid", "proyecto_nombre"])
        return Response({"status": "ok", "proyecto_uuid": str(proyecto_uuid_val)})


class TrasladoInventarioViewSet(BaseViewSet, inv_services.TrasladoInventarioServiceMixin):
    """
    ViewSet para Traslado de Inventario entre Sedes (F21):
    SOLICITADO -> APROBADO -> EN_TRANSITO -> RECIBIDO (o CANCELADO).
    Solo API — sin renderizado de offcanvas HTMX (misma reduccion de alcance
    que RecepcionCompraViewSet, documentada en F21_TRASLADOS_SEDES.md).
    """

    acciones_operador = (
        "create",
    )  # el OPERADOR solicita; aprobar, enviar, recibir y cancelar: ADMIN

    http_method_names = ["get", "post", "head", "options"]

    def get_serializer_class(self):
        if self.action == "list":
            return TrasladoInventarioListSerializer
        if self.action == "create":
            return TrasladoInventarioCreateSerializer
        return TrasladoInventarioDetailSerializer

    def _get_usuario_id(self, request):
        # El Perfil es perezoso: un cliente solo-API (JWT/Swagger) puede no tenerlo aun.
        from apps.perfil.services.crud_service import PerfilCRUDService

        if not request.user.is_authenticated:
            return None
        return PerfilCRUDService.create_profile(request.user).id

    def get_queryset(self):
        if self.action == "list":
            estado = self.request.query_params.get("estado")
            return self.get_qs_list(estado=estado)
        uuid_val = self.kwargs.get(self.lookup_url_kwarg)
        return self.get_qs_detail(uuid_val)

    def create(self, request, *args, **kwargs):
        """POST /api/v1/inventario/traslados/ — crea en SOLICITADO."""
        ok, reason = self._check_enforced_mode(request)
        if not ok:
            return Response({"detail": reason}, status=status.HTTP_405_METHOD_NOT_ALLOWED)
        usuario_id = self._get_usuario_id(request)
        if not usuario_id:
            return Response(
                {"detail": "El usuario autenticado no tiene un perfil asociado."},
                status=status.HTTP_403_FORBIDDEN,
            )
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            traslado = self.service_traslado_solicitar(usuario_id, serializer.validated_data)
            if get_rol(request.user) == "ADMIN":
                # Politica de aprobacion: lo que crea un ADMIN queda aprobado solo; el de un OPERADOR espera.
                traslado = self.service_traslado_aprobar(
                    str(traslado.uuid), usuario_id, autoaprobado=True
                )
        except ValidationError as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        out = TrasladoInventarioDetailSerializer(traslado)
        return Response(out.data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"], url_path="aprobar")
    def aprobar(self, request, uuid=None):
        ok, reason = self._check_enforced_mode(request)
        if not ok:
            return Response({"detail": reason}, status=status.HTTP_405_METHOD_NOT_ALLOWED)
        usuario_id = self._get_usuario_id(request)
        if not usuario_id:
            return Response(
                {"detail": "El usuario autenticado no tiene un perfil asociado."},
                status=status.HTTP_403_FORBIDDEN,
            )
        try:
            traslado = self.service_traslado_aprobar(uuid, usuario_id)
        except ValidationError as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(TrasladoInventarioDetailSerializer(traslado).data)

    @action(detail=True, methods=["post"], url_path="enviar")
    def enviar(self, request, uuid=None):
        ok, reason = self._check_enforced_mode(request)
        if not ok:
            return Response({"detail": reason}, status=status.HTTP_405_METHOD_NOT_ALLOWED)
        try:
            traslado = self.service_traslado_enviar(uuid)
        except ValidationError as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(TrasladoInventarioDetailSerializer(traslado).data)

    @action(detail=True, methods=["post"], url_path="recibir")
    def recibir(self, request, uuid=None):
        ok, reason = self._check_enforced_mode(request)
        if not ok:
            return Response({"detail": reason}, status=status.HTTP_405_METHOD_NOT_ALLOWED)
        usuario_id = self._get_usuario_id(request)
        if not usuario_id:
            return Response(
                {"detail": "El usuario autenticado no tiene un perfil asociado."},
                status=status.HTTP_403_FORBIDDEN,
            )
        try:
            traslado = self.service_traslado_recibir(uuid, usuario_id)
        except ValidationError as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(TrasladoInventarioDetailSerializer(traslado).data)

    @action(detail=True, methods=["post"], url_path="cancelar")
    def cancelar(self, request, uuid=None):
        ok, reason = self._check_enforced_mode(request)
        if not ok:
            return Response({"detail": reason}, status=status.HTTP_405_METHOD_NOT_ALLOWED)
        try:
            traslado = self.service_traslado_cancelar(uuid)
        except ValidationError as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(TrasladoInventarioDetailSerializer(traslado).data)
