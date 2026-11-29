"""
ViewSets para la app contabilidad.

WARNING: v2.60: ENFORCED MODE implementado.
POST/PATCH/PUT/DELETE solo para STAFF/ADMIN; no-staff recibe 405.
WARNING: v2.60: Alineado con Service Layer Pattern.
Referencia: https://www.django-rest-framework.org/api-guide/viewsets/
"""

import calendar
import logging
from datetime import date
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ObjectDoesNotExist
from django.core.exceptions import ValidationError as DjangoValidationError
from django.http import Http404, HttpResponse
from django.utils import timezone
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import MethodNotAllowed
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.filters import OrderingFilter, SearchFilter
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.contabilidad.api.serializers import (
    AnulacionInformeSerializer,
    AprobacionInformeSerializer,
    AprobarAsientosMesInputSerializer,
    AsientoContableDetailSerializer,
    AsientoContableListSerializer,
    AuxiliarTercerosOutputSerializer,
    BalancePruebaOutputSerializer,
    CatalogoMaestroNIIFDetailSerializer,
    CatalogoMaestroNIIFListSerializer,
    CierreAnualSerializer,
    ClasificarRetencionesInputSerializer,
    ClasificarRetencionesOutputSerializer,
    ConciliacionesInputSerializer,
    ConfiguracionRetencionesDetailSerializer,
    ConfiguracionRetencionesListSerializer,
    ContabilizarManualInputSerializer,
    CuentaContableDetailSerializer,
    CuentaContableListSerializer,
    DocumentoPendienteSerializer,
    EstadoResultadosNiifInputSerializer,
    EstadoResultadosOutputSerializer,
    EstadosFinancierosExportInputSerializer,
    LibroAuxiliarInputSerializer,
    LibroAuxiliarOutputSerializer,
    LibroDiarioSerializer,
    LineaPlantillaSerializer,
    MovimientoContableDetailSerializer,
    MovimientoContableListSerializer,
    PeriodoContableDetailSerializer,
    PeriodoContableListSerializer,
    PlantillaContableDetailSerializer,
    PlantillaContableListSerializer,
    ReaperturaPeriodoSerializer,
    ReporteFinancieroInputSerializer,
    RetencionDetailSerializer,
    RetencionesDeclaracionOutputSerializer,
    RetencionListSerializer,
    SituacionFinancieraInputSerializer,
    TipoComprobanteDetailSerializer,
    TipoComprobanteListSerializer,
)
from apps.contabilidad.integracion.dtos import ComprobanteManualDTO, LineaManual
from apps.contabilidad.integracion.extractores.facturas import motivo_bloqueo_modalidad_iva
from apps.contabilidad.models import (
    AsientoContable,
    CatalogoMaestroNIIF,
    ConfiguracionRetenciones,
    CuentaContable,
    LineaPlantilla,
    MovimientoContable,
    PeriodoContable,
    PlantillaContable,
    ReglaContable,
    Retencion,
    TipoComprobante,
)
from apps.contabilidad.services import (
    conciliaciones_service,
    estados_financieros,
    estados_financieros_export,
    informe_service,
    periodo_service,
)
from apps.contabilidad.services.business_service import ContabilidadBusinessService
from apps.contabilidad.services.cierre_anual_service import CierreAnualService
from apps.contabilidad.services.retenciones_service import RetencionesService
from apps.contabilidad.services.selectors import (
    AsientoContableSelector,
    CuentaContableSelector,
    PeriodoContableSelector,
    PlantillaContableSelector,
    TipoComprobanteSelector,
    auxiliar_terceros_selector,
    balance_prueba_selector,
    estado_resultados_selector,
    filtrar_cuentas_por_app_origen,
    get_asiento_by_identifier,
    get_cuenta_by_identifier,
    get_documento_pendiente,
    get_libro_diario_periodo,
    get_periodo_by_identifier,
    libro_auxiliar_selector,
    qs_facturas_pendientes,
    qs_gastos_pendientes,
    qs_inventario_movimientos_recientes_pendientes,
    qs_nominas_pendientes,
    qs_periodos_disponibles,
    retenciones_declaracion_selector,
)
from apps.core.api.base import BaseModelViewSet
from apps.core.api.mixins import FechaEnEjercicioMixin, ServiceErrorMixin, SintelServiceMixin
from apps.core.api.pagination import StandardResultsSetPagination
from apps.core.api.permissions import IsAdminOrReadOnly, IsAdminRole
from apps.core.api.renderers import SafeTemplateHTMLRenderer
from apps.core.datatable import ColumnFilter, ColumnFilterType, DataTableServer, DataTableSpec
from apps.perfil.services.crud_service import PerfilCRUDService

logger = logging.getLogger(__name__)


def _a_bool(valor) -> bool:
    """Booleano de un JSON o formulario; cualquier otra cosa es un 400 (no se guarda 'abc')."""
    if isinstance(valor, bool):
        return valor
    texto = str(valor).strip().lower()
    if texto in ("true", "1", "on", "si"):
        return True
    if texto in ("false", "0", "off", "no"):
        return False
    raise DjangoValidationError({"activo": "Valor booleano invalido."})


def _status_de_error(exc: Exception) -> int:
    """Status para los `except Exception` heredados que respondian 500 a todo
    (un asiento inexistente daba 500). Mismo criterio que ServiceErrorMixin."""
    if isinstance(exc, ObjectDoesNotExist | Http404):
        return status.HTTP_404_NOT_FOUND
    if isinstance(exc, DRFValidationError):
        return status.HTTP_422_UNPROCESSABLE_ENTITY
    if isinstance(exc, DjangoValidationError):
        return status.HTTP_400_BAD_REQUEST
    return status.HTTP_500_INTERNAL_SERVER_ERROR


def _decimal_from_value(value):
    """Convierte valores del timeline a Decimal sin propagar None/string vacio."""
    if value in (None, ""):
        return Decimal("0")
    return Decimal(str(value))


def _date_from_timeline(value):
    """Extrae YYYY-MM-DD del timeline como date para templates/serializers."""
    raw = str(value or "")[:10]
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return None


class ContabilidadServiceMixin(SintelServiceMixin):
    """Bridge layer that decouples viewsets from direct business logic calls."""

    service_class = ContabilidadBusinessService
    mutation_lookup_fields = ("id", "uuid")

    def get_mutation_queryset(self, model_class, *extra_fields):
        fields = list(self.mutation_lookup_fields)
        fields.extend(extra_fields)
        return model_class.objects.only(*fields)


class CuentaContableViewSet(ServiceErrorMixin, ContabilidadServiceMixin, BaseModelViewSet):
    """
    ViewSet para CuentaContable.
    [ARCHITECTURE v3.5]
    - SSoT: Selectors para lectura, Business Service para escritura.

    """

    permission_classes = [IsAdminOrReadOnly]
    pagination_class = StandardResultsSetPagination
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_fields = ["tipo", "activa", "cuenta_padre"]
    search_fields = ["codigo", "nombre", "descripcion"]
    ordering_fields = ["codigo", "nombre", "tipo"]
    ordering = ["codigo"]

    def get_serializer_class(self):
        if self.action in ["retrieve", "render_offcanvas_editar", "render_offcanvas_detalle"]:
            return CuentaContableDetailSerializer
        return CuentaContableListSerializer

    def get_queryset(self):
        if self.action == "list":
            qs = CuentaContableSelector.get_qs_list().order_by("codigo")

            # Filtro por app de origen (restringe a prefijos PUC relevantes)
            app_origen = self.request.query_params.get("app_origen", "").strip()
            if app_origen:
                qs = filtrar_cuentas_por_app_origen(qs, app_origen)

            # Filtro por prefijo de código (ej. codigo_prefix=15 para activos, 51 para gastos)
            codigo_prefix = self.request.query_params.get("codigo_prefix", "").strip()
            if codigo_prefix:
                qs = qs.filter(codigo__startswith=codigo_prefix)

            # solo_auxiliares=true → solo nivel 6 (unico nivel que recibe movimientos contables)
            solo_auxiliares = self.request.query_params.get("solo_auxiliares", "").lower() == "true"
            if solo_auxiliares:
                qs = qs.filter(nivel=6)

            # Soporte lookup por UUID para resolucion de nombre desde apps externas (§18 HTTP pull)
            uuid_param = self.request.query_params.get("uuid", "").strip()
            if uuid_param:
                qs = qs.filter(uuid=uuid_param)

            return qs
        elif self.action in ["retrieve", "render_offcanvas_detalle", "render_offcanvas_editar"]:
            return CuentaContableSelector.get_qs_detail()
        return self.get_mutation_queryset(CuentaContable)

    @action(detail=False, methods=["post"], url_path="dt")
    def dt(self, request):
        """
        DataTables 3.x server-side (mismo patron ya validado en Ventas/
        Bancos/Facturas/Clientes/Proveedores/Compras/Gastos/Empleados/
        Proyectos/Inventario -- ver docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md).
        Reemplaza CuentaContableTable/CuentaContableTableView (django-tables2,
        retirados) para el Plan de Cuentas. Periodos/Asientos/Retenciones/
        Plantillas NO migrados en esta pasada.
        """
        base_qs = CuentaContableSelector.get_qs_list().order_by("codigo")

        spec = DataTableSpec(
            fields_map={0: "codigo", 1: "nombre", 2: "tipo", 3: "activa", 4: "created_at"},
            search_fields=["codigo", "nombre", "descripcion"],
            base_qs=base_qs,
            serializer=CuentaContableListSerializer,
            column_filters={
                0: ColumnFilter("codigo", ColumnFilterType.ICONTAINS),
                1: ColumnFilter("nombre", ColumnFilterType.ICONTAINS),
                2: ColumnFilter("tipo", ColumnFilterType.EXACT),
                3: ColumnFilter("activa", ColumnFilterType.EXACT),
                4: ColumnFilter("created_at", ColumnFilterType.DATE_RANGE),
            },
        )
        return DataTableServer(spec).handle(request)

    def create(self, request, *args, **kwargs):
        try:
            # DSV: el serializer valida tipo, nivel, codigo, nombre y resuelve el padre.
            entrada = CuentaContableDetailSerializer(data=request.data)
            entrada.is_valid(raise_exception=True)
            resultado = self.service.crear_cuenta(dict(entrada.validated_data))

            cuenta = CuentaContable.objects.get(id=resultado["id"])
            serializer = CuentaContableDetailSerializer(cuenta, context={"request": request})
            return Response(serializer.data, status=status.HTTP_201_CREATED)
        except Exception as e:
            return self.handle_service_error(e)

    def update(self, request, *args, **kwargs):
        try:
            # WARNING: BUGFIX: self.get_object().id (no kwargs.get('pk')) para
            # forzar la resolucion via get_mutation_queryset().
            instancia = self.get_object()
            cuenta_id = instancia.id
            # PUT y PATCH se tratan como parciales: solo se persiste lo enviado.
            entrada = CuentaContableDetailSerializer(instancia, data=request.data, partial=True)
            entrada.is_valid(raise_exception=True)
            resultado = self.service.actualizar_cuenta(cuenta_id, dict(entrada.validated_data))

            cuenta = CuentaContable.objects.get(id=resultado["id"])
            serializer = CuentaContableDetailSerializer(cuenta, context={"request": request})
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return self.handle_service_error(e)

    def destroy(self, request, *args, **kwargs):
        try:
            cuenta_identifier = kwargs.get("uuid") or kwargs.get("pk")
            cuenta = get_cuenta_by_identifier(cuenta_identifier)
            self.service.eliminar_cuenta(cuenta.id)
            return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return self.handle_service_error(e)

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/crear",
    )
    def render_offcanvas_crear(self, request):
        """
        Endpoint HTMX RESTful para cargar offcanvas de creación de cuentas contables.

        WARNING: v2.60: Feature-Sliced Architecture - Template dedicado para creación
        - GET /api/v1/contabilidad/cuentas-contables/render-offcanvas/crear/ → Modo creación

        Returns:
            Template HTML: contabilidad/partials/cuenta_offcanvas_form.html
        """
        context = {"cuenta": None}
        return Response(context, template_name="contabilidad/partials/cuenta_offcanvas_form.html")

    @action(
        detail=True,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/editar",
    )
    def render_offcanvas_editar(self, request, **kwargs):
        """HTMX: Carga offcanvas de edición."""
        try:
            cuenta_identifier = kwargs.get("uuid") or kwargs.get("pk")
            cuenta = get_cuenta_by_identifier(cuenta_identifier)
            serializer = self.get_serializer(cuenta)
            return Response(
                {"cuenta": serializer.data},
                template_name="contabilidad/partials/cuenta_offcanvas_form.html",
            )
        except Exception as e:
            logger.error(f"Error en render_offcanvas_editar: {e}")
            return Response({"detail": [str(e)]}, status=_status_de_error(e))

    @action(
        detail=True,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/detalle",
    )
    def render_offcanvas_detalle(self, request, **kwargs):
        """HTMX: Carga offcanvas de detalle."""
        try:
            cuenta_identifier = kwargs.get("uuid") or kwargs.get("pk")
            cuenta = get_cuenta_by_identifier(cuenta_identifier)
            serializer = self.get_serializer(cuenta)
            return Response(
                {"cuenta": serializer.data, "padre": cuenta.cuenta_padre},
                template_name="contabilidad/partials/cuenta_offcanvas_detalle.html",
            )
        except Exception as e:
            logger.error(f"Error en render_offcanvas_detalle: {e}")
            return Response(
                {"error": str(e)},
                template_name="contabilidad/partials/cuenta_offcanvas_detalle.html",
                status=_status_de_error(e),
            )

    @action(detail=False, methods=["post"], url_path="sincronizar")
    def sincronizar(self, request):
        """
        POST /api/v1/contabilidad/cuentas-contables/sincronizar/
        Crea en CuentaContable todas las entradas del CatalogoMaestroNIIF
        que aun no existen. Idempotente.
        Requiere que el catalogo este poblado (make poblar-catalogo).
        """
        try:
            resultado = self.service.sincronizar_cuentas_plan()
            return Response(resultado, status=status.HTTP_200_OK)
        except Exception as e:
            return self.handle_service_error(e)

    @action(detail=False, methods=["get"], url_path="cuentas-proveedor")
    def cuentas_proveedor(self, request):
        """
        Retorna cuentas filtradas para proveedores (gastos/pasivos).
        """
        try:
            qs = CuentaContableSelector.get_qs_list().order_by("codigo")
            qs = filtrar_cuentas_por_app_origen(qs, "gastos")
            serializer = CuentaContableListSerializer(qs, many=True)
            return Response(serializer.data)
        except Exception as e:
            logger.error(f"Error en cuentas_proveedor: {e}")
            return Response({"detail": str(e)}, status=_status_de_error(e))


class AsientoContableViewSet(
    FechaEnEjercicioMixin, ServiceErrorMixin, ContabilidadServiceMixin, BaseModelViewSet
):
    """
    ViewSet para AsientoContable.

    WARNING: v2.40: ENFORCED MODE - POST/PATCH/PUT/DELETE solo para STAFF/ADMIN.
    WARNING: v2.37: Usa AsientoContableSelector.get_qs_list() y AsientoContableSelector.get_qs_detail() del service.
    WARNING: OPTIMIZACIÓN: NO usa .all(), usa only() para reducir SELECT.
    """

    permission_classes = [IsAdminOrReadOnly]
    pagination_class = StandardResultsSetPagination
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_fields = ["estado", "fecha"]
    search_fields = ["numero", "descripcion"]
    ordering_fields = ["fecha", "numero", "total_debe", "total_haber", "created_at"]
    ordering = ["-fecha", "-numero"]

    def get_serializer_class(self):
        """Selecciona el serializer según la acción."""
        if self.action == "retrieve":
            return AsientoContableDetailSerializer
        return AsientoContableListSerializer

    def get_queryset(self):
        """
        QuerySet optimizado usando AsientoContableSelector.get_qs_list() y AsientoContableSelector.get_qs_detail() del service.

        WARNING: v2.37: Alineado con Service Layer Pattern.
        """
        if self.action == "list":
            return AsientoContableSelector.get_qs_list().order_by("-fecha", "-numero")
        elif self.action == "retrieve":
            return AsientoContableSelector.get_qs_detail()
        else:
            return self.get_mutation_queryset(AsientoContable, "numero", "estado", "fecha").filter()

    def retrieve(self, request, *args, **kwargs):
        """Soporte para IDs numéricos y UUIDs."""
        try:
            asiento_identifier = kwargs.get("uuid") or kwargs.get("pk")
            asiento = get_asiento_by_identifier(asiento_identifier)
            serializer = self.get_serializer(asiento)
            return Response(serializer.data)
        except Exception as e:
            logger.error(f"Error en retrieve: {e}")
            return Response({"detail": [str(e)]}, status=_status_de_error(e))

    @action(detail=False, methods=["post"], url_path="dt")
    def dt(self, request):
        """
        DataTables 3.x server-side (mismo patron ya validado en Ventas/
        Bancos/Facturas/Clientes/Proveedores/Compras/Gastos/Empleados/
        Proyectos/Inventario/Contabilidad -- ver
        docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md). Reemplaza
        AsientoContableTable/AsientoContableTableView (django-tables2,
        retirados). movimientos_count/cuadratura ya son
        SerializerMethodField en AsientoContableListSerializer (cuentan
        directo sobre el objeto, sin anotacion previa necesaria). El filtro
        `?cuadratura=cuadrado|no_cuadrado` del TableView viejo se omite --
        no es un filtro de columna simple (compara 2 campos entre si), trim
        deliberado igual que otras migraciones de esta pasada.
        """
        base_qs = AsientoContableSelector.get_qs_list()

        spec = DataTableSpec(
            fields_map={
                0: "numero",
                1: "fecha",
                2: "descripcion",
                3: "estado",
                5: "total_debe",
                6: "total_haber",
            },
            search_fields=["numero", "descripcion"],
            base_qs=base_qs,
            serializer=AsientoContableListSerializer,
            column_filters={
                0: ColumnFilter("numero", ColumnFilterType.ICONTAINS),
                1: ColumnFilter("fecha", ColumnFilterType.DATE_RANGE),
                3: ColumnFilter("estado", ColumnFilterType.EXACT),
                5: ColumnFilter("total_debe", ColumnFilterType.NUMBER_RANGE),
                6: ColumnFilter("total_haber", ColumnFilterType.NUMBER_RANGE),
            },
        )
        return DataTableServer(spec).handle(request)

    def create(self, request, *args, **kwargs):
        try:
            payload = request.data.copy()

            perfil = PerfilCRUDService.perfil_de(request.user)
            resultado = self.service.crear_asiento(payload, creado_por=perfil)
            self.service.marcar_aprobador(resultado["id"], perfil)

            asiento = AsientoContableSelector.get_qs_detail().get(id=resultado["id"])
            serializer = AsientoContableDetailSerializer(asiento, context={"request": request})
            return Response(serializer.data, status=status.HTTP_201_CREATED)
        except Exception as e:
            return self.handle_service_error(e)

    def update(self, request, *args, **kwargs):
        try:
            asiento_identifier = kwargs.get("uuid") or kwargs.get("pk")
            asiento = get_asiento_by_identifier(asiento_identifier)
            resultado = self.service.actualizar_asiento(asiento.id, request.data)
            self.service.marcar_aprobador(
                resultado["id"], PerfilCRUDService.perfil_de(request.user)
            )
            asiento = AsientoContableSelector.get_qs_detail().get(id=resultado["id"])
            serializer = AsientoContableDetailSerializer(asiento, context={"request": request})
            return Response(serializer.data)
        except Exception as e:
            return self.handle_service_error(e)

    def destroy(self, request, *args, **kwargs):
        identifier = str(kwargs.get("uuid") or kwargs.get("pk") or "")
        if not identifier:
            return Response(
                {"error": "missing_id", "message": "UUID requerido"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            asiento = get_asiento_by_identifier(identifier)
            # Cualquier estado: se corrige borrando (y generando de nuevo), sin reversos
            self.service.eliminar_asiento(
                asiento.id, usuario=PerfilCRUDService.perfil_de(request.user)
            )
            return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return self.handle_service_error(e)

    @action(detail=True, methods=["post"], url_path="aprobar")
    def aprobar(self, request, **kwargs):
        try:
            asiento_identifier = kwargs.get("uuid") or kwargs.get("pk")
            asiento = get_asiento_by_identifier(asiento_identifier)
            self.service.aprobar_asiento(
                asiento.id, aprobado_por=PerfilCRUDService.perfil_de(request.user)
            )
            asiento = AsientoContableSelector.get_qs_detail().get(id=asiento.id)
            serializer = AsientoContableDetailSerializer(asiento, context={"request": request})
            return Response(serializer.data)
        except Exception as e:
            return self.handle_service_error(e)

    @extend_schema(request=None, responses={201: AsientoContableDetailSerializer})
    @action(detail=True, methods=["post"], url_path="recrear", permission_classes=[IsAdminRole])
    def recrear(self, request, **kwargs):
        """
        Borra el asiento (y los que dependen de el) y lo genera de nuevo desde su documento (solo ADMIN).
        Responde el asiento nuevo; si no se puede generar, no se borra nada.
        """
        try:
            asiento = get_asiento_by_identifier(kwargs.get("uuid") or kwargs.get("pk"))
            resultado = self.service.recrear_asiento(
                asiento.id, usuario=PerfilCRUDService.perfil_de(request.user)
            )
            nuevo = AsientoContableSelector.get_qs_detail().get(id=resultado["id"])
            serializer = AsientoContableDetailSerializer(nuevo, context={"request": request})
            return Response(serializer.data, status=status.HTTP_201_CREATED)
        except Exception as e:
            return self.handle_service_error(e)

    @extend_schema(request=AprobarAsientosMesInputSerializer, responses={200: OpenApiTypes.OBJECT})
    @action(
        detail=False,
        methods=["post"],
        url_path="aprobar-mes",
        permission_classes=[IsAdminRole],
    )
    def aprobar_mes(self, request):
        """
        Aprobacion masiva de los asientos en BORRADOR de un mes (solo ADMIN).
        POST {"periodo": "2026-03"} solo informa que se aprobaria; con "confirmar": true los aprueba, cada uno con
        las reglas de `aprobar/` (cuadre y periodo abierto), e informa los que fallen.
        """
        try:
            entrada = AprobarAsientosMesInputSerializer(data=request.data)
            entrada.is_valid(raise_exception=True)
            datos = entrada.validated_data
            resultado = self.service.aprobar_asientos_del_mes(
                datos["periodo"],
                aprobado_por=PerfilCRUDService.perfil_de(request.user),
                confirmar=datos["confirmar"],
            )
            resultado["desde"] = resultado["desde"].isoformat()
            resultado["hasta"] = resultado["hasta"].isoformat()
            return Response(estados_financieros.a_json(resultado), status=status.HTTP_200_OK)
        except Exception as e:
            return self.handle_service_error(e)

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="reporte",
    )
    def reporte_page(self, request):
        """
        Endpoint HTMX/UI para cargar la página de reportes financieros.

        WARNING: v3.5: Feature-Sliced UI - Template dedicado
        """
        return Response({}, template_name="contabilidad/reporte_page.html")

    @action(
        methods=["GET"],
        detail=False,
        url_path="reporte-balance-prueba",
        permission_classes=[IsAuthenticated],
    )
    def balance_prueba(self, request):
        """
        Retorna el Balance de Prueba (Saldos y Movimientos) para un periodo.
        GET /api/v1/contabilidad/asientos-contables/reporte-balance-prueba/?fecha_inicio=...&fecha_fin=...
        """
        serializer = ReporteFinancieroInputSerializer(data=request.query_params)
        serializer.is_valid(raise_exception=True)

        data = serializer.validated_data

        # Invocación al selector
        resultado = balance_prueba_selector(
            fecha_inicio=data["fecha_inicio"], fecha_fin=data["fecha_fin"]
        )

        # Serialización de salida
        output = BalancePruebaOutputSerializer(resultado, many=True)
        return Response(output.data, status=status.HTTP_200_OK)

    @extend_schema(
        parameters=[
            OpenApiParameter("periodo", str, description="Mes a declarar (YYYY-MM)."),
            OpenApiParameter("fecha_inicio", str, description="Inicio del rango (YYYY-MM-DD)."),
            OpenApiParameter("fecha_fin", str, description="Fin del rango (YYYY-MM-DD)."),
        ],
        responses=RetencionesDeclaracionOutputSerializer,
    )
    @action(
        methods=["GET"],
        detail=False,
        url_path="reporte-retenciones",
        permission_classes=[IsAuthenticated],
    )
    def reporte_retenciones(self, request):
        """
        Retenciones del periodo para preparar el F-350 y su cuadre con las cuentas 2365/2367/2368.
        GET /api/v1/contabilidad/asientos-contables/reporte-retenciones/?periodo=YYYY-MM
        """
        serializer = ReporteFinancieroInputSerializer(data=request.query_params)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        resultado = retenciones_declaracion_selector(
            fecha_inicio=data["fecha_inicio"], fecha_fin=data["fecha_fin"]
        )
        return Response(
            RetencionesDeclaracionOutputSerializer(resultado).data, status=status.HTTP_200_OK
        )

    @extend_schema(
        parameters=[
            OpenApiParameter("anio", int, description="Ano gravable completo (YYYY)."),
            OpenApiParameter("fecha_inicio", str, description="Inicio del rango (YYYY-MM-DD)."),
            OpenApiParameter("fecha_fin", str, description="Fin del rango (YYYY-MM-DD)."),
        ],
        responses=AuxiliarTercerosOutputSerializer,
    )
    @action(
        methods=["GET"],
        detail=False,
        url_path="reporte-auxiliar-terceros",
        permission_classes=[IsAuthenticated],
    )
    def reporte_auxiliar_terceros(self, request):
        """
        Auxiliar por tercero (ingresos, costos y gastos, retenciones, saldos de cartera y cuentas por pagar)
        para preparar la informacion exogena.
        GET /api/v1/contabilidad/asientos-contables/reporte-auxiliar-terceros/?anio=YYYY
        """
        anio = request.query_params.get("anio")
        if anio:
            if not anio.isdigit() or not 2000 <= int(anio) <= 2100:
                return Response(
                    {"anio": ["Ano invalido. Use YYYY."]}, status=status.HTTP_400_BAD_REQUEST
                )
            rango = {
                "fecha_inicio": date(int(anio), 1, 1),
                "fecha_fin": date(int(anio), 12, 31),
            }
        else:
            entrada = ReporteFinancieroInputSerializer(data=request.query_params)
            entrada.is_valid(raise_exception=True)
            rango = entrada.validated_data
        resultado = auxiliar_terceros_selector(
            fecha_inicio=rango["fecha_inicio"], fecha_fin=rango["fecha_fin"]
        )
        return Response(AuxiliarTercerosOutputSerializer(resultado).data, status=status.HTTP_200_OK)

    @extend_schema(
        parameters=[LibroAuxiliarInputSerializer], responses=LibroAuxiliarOutputSerializer
    )
    @action(
        methods=["GET"],
        detail=False,
        url_path="reporte-libro-auxiliar",
        permission_classes=[IsAuthenticated],
    )
    def reporte_libro_auxiliar(self, request):
        """
        Libro auxiliar: movimientos aprobados de unas cuentas, con saldo corrido y el asiento de cada uno.
        GET /api/v1/contabilidad/asientos-contables/reporte-libro-auxiliar/?cuentas=1305&tercero=900123456
        """
        entrada = LibroAuxiliarInputSerializer(data=request.query_params)
        entrada.is_valid(raise_exception=True)
        resultado = libro_auxiliar_selector(**entrada.validated_data)
        return Response(LibroAuxiliarOutputSerializer(resultado).data, status=status.HTTP_200_OK)

    @action(
        methods=["GET"],
        detail=False,
        url_path="reporte-estado-resultados",
        permission_classes=[IsAuthenticated],
    )
    def estado_resultados(self, request):
        """
        Retorna el Estado de Resultados (P&G) para un periodo.
        GET /api/v1/contabilidad/asientos-contables/reporte-estado-resultados/?fecha_inicio=...&fecha_fin=...
        """
        serializer = ReporteFinancieroInputSerializer(data=request.query_params)
        serializer.is_valid(raise_exception=True)

        data = serializer.validated_data

        # Invocación al selector
        resultado = estado_resultados_selector(
            fecha_inicio=data["fecha_inicio"], fecha_fin=data["fecha_fin"]
        )

        # Serialización de salida
        output = EstadoResultadosOutputSerializer(resultado)
        return Response(output.data, status=status.HTTP_200_OK)

    @extend_schema(parameters=[ConciliacionesInputSerializer], responses={200: OpenApiTypes.OBJECT})
    @action(
        methods=["GET"],
        detail=False,
        url_path="reporte-conciliaciones",
        permission_classes=[IsAuthenticated],
    )
    def reporte_conciliaciones(self, request):
        """
        Cada saldo que lleva un modulo (bancos, cartera, cuentas por pagar, activos fijos) contra el mayor.
        GET /api/v1/contabilidad/asientos-contables/reporte-conciliaciones/?corte=YYYY-MM-DD
        De uso interno y solo lectura: muestra las diferencias, no las ajusta.
        """
        entrada = ConciliacionesInputSerializer(data=request.query_params)
        entrada.is_valid(raise_exception=True)
        return Response(
            estados_financieros.a_json(
                conciliaciones_service.conciliaciones(entrada.validated_data["corte"])
            ),
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        parameters=[SituacionFinancieraInputSerializer], responses={200: OpenApiTypes.OBJECT}
    )
    @action(
        methods=["GET"],
        detail=False,
        url_path="reporte-situacion-financiera",
        permission_classes=[IsAuthenticated],
    )
    def situacion_financiera(self, request):
        """
        Estado de Situacion Financiera NIIF (Grupo 2), comparativo, con notas, porcentajes y variaciones.
        GET /api/v1/contabilidad/asientos-contables/reporte-situacion-financiera/?corte=YYYY-MM-DD
        Solo cuenta asientos APROBADOS. `comparar_con` (por defecto el mismo dia del año anterior),
        `sin_comparativo=true` y `detalle=true` (cuentas del PUC por rubro) son opcionales.
        """
        entrada = SituacionFinancieraInputSerializer(data=request.query_params)
        entrada.is_valid(raise_exception=True)
        datos = entrada.validated_data
        return Response(
            estados_financieros.a_json(
                estados_financieros.situacion_financiera(
                    datos["corte"],
                    datos.get("comparar_con"),
                    comparativo=not datos["sin_comparativo"],
                    detalle=datos["detalle"],
                )
            ),
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        parameters=[SituacionFinancieraInputSerializer], responses={200: OpenApiTypes.OBJECT}
    )
    @action(
        methods=["GET"],
        detail=False,
        url_path="reporte-notas-estados-financieros",
        permission_classes=[IsAuthenticated],
    )
    def notas_estados_financieros(self, request):
        """
        Notas a los estados financieros del año que termina en `corte` (numeradas como las de 2025). Cada nota sale
        de las cuentas del PUC de su rubro y concilia con el balance y el estado de resultados.
        GET .../reporte-notas-estados-financieros/?corte=YYYY-MM-DD
        """
        entrada = SituacionFinancieraInputSerializer(data=request.query_params)
        entrada.is_valid(raise_exception=True)
        datos = entrada.validated_data
        return Response(
            estados_financieros.a_json(
                estados_financieros.notas_estados_financieros(
                    datos["corte"],
                    datos.get("comparar_con"),
                    comparativo=not datos["sin_comparativo"],
                )
            ),
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        parameters=[EstadosFinancierosExportInputSerializer], responses={200: OpenApiTypes.OBJECT}
    )
    @action(
        methods=["GET"],
        detail=False,
        url_path="reporte-estados-financieros",
        permission_classes=[IsAuthenticated],
    )
    def estados_financieros_paquete(self, request):
        """
        Las tablas del paquete de estados financieros (las mismas que se descargan en Excel y PDF) para pintarlas
        en pantalla. GET .../reporte-estados-financieros/?corte=YYYY-MM-DD[&sin_comparativo=true]
        """
        entrada = EstadosFinancierosExportInputSerializer(data=request.query_params)
        entrada.is_valid(raise_exception=True)
        datos = entrada.validated_data
        paquete = estados_financieros_export.construir(
            datos["corte"], comparativo=not datos["sin_comparativo"]
        )
        paquete["corte"] = paquete["corte"].isoformat()
        return Response(estados_financieros.a_json(paquete), status=status.HTTP_200_OK)

    @extend_schema(
        parameters=[EstadosFinancierosExportInputSerializer], responses={200: OpenApiTypes.BINARY}
    )
    @action(
        methods=["GET"],
        detail=False,
        url_path="reporte-estados-financieros-export",
        permission_classes=[IsAuthenticated],
    )
    def estados_financieros_export(self, request):
        """
        Descarga el paquete de estados financieros NIIF (situacion financiera, resultados, flujo de efectivo y
        notas) del año que termina en `corte`, en Excel o PDF.
        GET .../reporte-estados-financieros-export/?corte=YYYY-MM-DD&formato=xlsx|pdf
        """
        entrada = EstadosFinancierosExportInputSerializer(data=request.query_params)
        entrada.is_valid(raise_exception=True)
        datos = entrada.validated_data
        contenido, mime, nombre = estados_financieros_export.exportar(
            datos["corte"], datos["formato"], comparativo=not datos["sin_comparativo"]
        )
        respuesta = HttpResponse(contenido, content_type=mime)
        respuesta["Content-Disposition"] = f'attachment; filename="{nombre}"'
        return respuesta

    @extend_schema(
        parameters=[EstadoResultadosNiifInputSerializer], responses={200: OpenApiTypes.OBJECT}
    )
    @action(
        methods=["GET"],
        detail=False,
        url_path="reporte-flujo-efectivo",
        permission_classes=[IsAuthenticated],
    )
    def flujo_efectivo(self, request):
        """
        Estado de Flujos de Efectivo (metodo indirecto) con variaciones del balance, comparativo.
        GET .../reporte-flujo-efectivo/?fecha_inicio=...&fecha_fin=... El flujo neto es el cambio real de efectivo
        y `verificacion` lo comprueba contra la contabilidad.
        """
        entrada = EstadoResultadosNiifInputSerializer(data=request.query_params)
        entrada.is_valid(raise_exception=True)
        datos = entrada.validated_data
        return Response(
            estados_financieros.a_json(
                estados_financieros.flujo_efectivo(
                    datos["fecha_inicio"],
                    datos["fecha_fin"],
                    datos.get("comparar_inicio"),
                    datos.get("comparar_fin"),
                    comparativo=not datos["sin_comparativo"],
                )
            ),
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        parameters=[EstadoResultadosNiifInputSerializer], responses={200: OpenApiTypes.OBJECT}
    )
    @action(
        methods=["GET"],
        detail=False,
        url_path="reporte-cambios-patrimonio",
        permission_classes=[IsAuthenticated],
    )
    def cambios_patrimonio(self, request):
        """
        Estado de Cambios en el Patrimonio del periodo (saldo inicial, ajustes de apertura, resultado, otros
        movimientos y saldo final por componente), desde el mismo libro que el balance.
        GET .../reporte-cambios-patrimonio/?fecha_inicio=...&fecha_fin=...
        """
        entrada = EstadoResultadosNiifInputSerializer(data=request.query_params)
        entrada.is_valid(raise_exception=True)
        datos = entrada.validated_data
        return Response(
            estados_financieros.a_json(
                estados_financieros.cambios_patrimonio(datos["fecha_inicio"], datos["fecha_fin"])
            ),
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        parameters=[EstadoResultadosNiifInputSerializer], responses={200: OpenApiTypes.OBJECT}
    )
    @action(
        methods=["GET"],
        detail=False,
        url_path="reporte-estado-resultados-niif",
        permission_classes=[IsAuthenticated],
    )
    def estado_resultados_niif(self, request):
        """
        Estado de Resultados NIIF por funcion (ingresos, costo, gastos de administracion y ventas, financieros,
        impuesto), comparativo. GET .../reporte-estado-resultados-niif/?fecha_inicio=...&fecha_fin=...
        """
        entrada = EstadoResultadosNiifInputSerializer(data=request.query_params)
        entrada.is_valid(raise_exception=True)
        datos = entrada.validated_data
        return Response(
            estados_financieros.a_json(
                estados_financieros.estado_resultados(
                    datos["fecha_inicio"],
                    datos["fecha_fin"],
                    datos.get("comparar_inicio"),
                    datos.get("comparar_fin"),
                    comparativo=not datos["sin_comparativo"],
                    detalle=datos["detalle"],
                )
            ),
            status=status.HTTP_200_OK,
        )

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/crear",
    )
    def render_offcanvas_crear(self, request):
        """
        Endpoint HTMX RESTful para cargar offcanvas de creación de asientos contables.

        WARNING: v2.60: Feature-Sliced Architecture - Template dedicado para creación
        - GET /api/v1/contabilidad/asientos-contables/render-offcanvas/crear/ → Modo creación

        Returns:
            Template HTML: contabilidad/partials/asiento_offcanvas_form.html
        """
        context = {"asiento": None}
        return Response(context, template_name="contabilidad/partials/asiento_offcanvas_form.html")

    @action(
        detail=True,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/editar",
    )
    def render_offcanvas_editar(self, request, uuid=None):
        """HTMX: Carga offcanvas de edición."""
        try:
            asiento = get_asiento_by_identifier(uuid)

            serializer = AsientoContableDetailSerializer(asiento, context={"request": request})
            return Response(
                {"asiento": serializer.data},
                template_name="contabilidad/partials/asiento_offcanvas_editar.html",
            )
        except Exception as e:
            logger.error(f"Error en render_offcanvas_editar: {e}")
            return Response(
                {"error": str(e)},
                template_name="contabilidad/partials/asiento_offcanvas_editar.html",
                status=_status_de_error(e),
            )

    @action(
        detail=True,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/detalle",
    )
    def render_offcanvas_detalle(self, request, uuid=None):
        """HTMX: Carga offcanvas de detalle."""
        try:
            asiento = get_asiento_by_identifier(uuid)

            serializer = AsientoContableDetailSerializer(asiento, context={"request": request})
            # Los totales viajan como texto: la plantilla no puede restarlos.
            diferencia = abs(
                (asiento.total_debe or Decimal("0")) - (asiento.total_haber or Decimal("0"))
            )
            return Response(
                {"asiento": serializer.data, "diferencia": diferencia},
                template_name="contabilidad/partials/asiento_offcanvas_detalle.html",
            )
        except Exception as e:
            logger.error(f"Error en render_offcanvas_detalle: {e}")
            return Response(
                {"error": str(e)},
                template_name="contabilidad/partials/asiento_offcanvas_detalle.html",
                status=_status_de_error(e),
            )


class MovimientoContableViewSet(ServiceErrorMixin, ContabilidadServiceMixin, BaseModelViewSet):
    """
    ViewSet para MovimientoContable.
    [ARCHITECTURE v3.5]
    """

    permission_classes = [IsAdminOrReadOnly]
    # El modelo no tiene uuid: el detalle se resuelve por id.
    lookup_field = "id"
    pagination_class = StandardResultsSetPagination
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_fields = ["asiento", "cuenta"]
    search_fields = ["descripcion", "cuenta__nombre"]
    ordering_fields = ["asiento", "orden", "debe", "haber"]
    ordering = ["asiento", "orden"]

    def get_serializer_class(self):
        if self.action == "retrieve":
            return MovimientoContableDetailSerializer
        return MovimientoContableListSerializer

    def get_queryset(self):
        list_fields = ("id", "asiento", "cuenta", "orden", "debe", "haber", "descripcion")
        return (
            MovimientoContable.objects.filter()
            .only(*list_fields)
            .select_related("cuenta")
            .order_by("asiento", "orden")
        )

    def create(self, request, *args, **kwargs):
        try:
            payload = request.data.copy()

            resultado = self.service.crear_movimiento(payload)

            serializer = MovimientoContableDetailSerializer(resultado, context={"request": request})
            return Response(serializer.data, status=status.HTTP_201_CREATED)
        except Exception as e:
            return self.handle_service_error(e)

    def update(self, request, *args, **kwargs):
        try:
            # WARNING: BUGFIX: self.get_object().id (no kwargs.get('pk')) para
            # forzar la resolucion via get_queryset().
            mov_id = self.get_object().id
            payload = request.data.copy()

            resultado = self.service.actualizar_movimiento(mov_id, payload)

            serializer = MovimientoContableDetailSerializer(resultado, context={"request": request})
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return self.handle_service_error(e)

    def destroy(self, request, *args, **kwargs):
        try:
            mov_id = self.get_object().id
            self.service.eliminar_movimiento(mov_id)
            return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return self.handle_service_error(e)


class CatalogoMaestroNIIFViewSet(ServiceErrorMixin, ContabilidadServiceMixin, BaseModelViewSet):
    """
    ViewSet para CatalogoMaestroNIIF (Catálogo oficial NIIF Colombia).
    [ARCHITECTURE v3.5]
    """

    permission_classes = [IsAdminOrReadOnly]
    # El modelo no tiene uuid: el detalle se resuelve por id.
    lookup_field = "id"
    pagination_class = StandardResultsSetPagination
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_fields = ["nivel", "naturaleza", "activa"]
    search_fields = ["codigo", "nombre"]
    ordering_fields = ["codigo", "nombre", "nivel"]
    ordering = ["codigo"]

    def get_serializer_class(self):
        if self.action == "retrieve":
            return CatalogoMaestroNIIFDetailSerializer
        return CatalogoMaestroNIIFListSerializer

    def get_queryset(self):
        if self.action in ["list", "buscar_por_tipo"]:
            return CatalogoMaestroNIIF.objects.only(
                "id", "codigo", "nombre", "nivel", "naturaleza", "activa"
            ).order_by("codigo")
        return (
            CatalogoMaestroNIIF.objects.only(
                "id", "codigo", "nombre", "nivel", "naturaleza", "activa"
            )
            .prefetch_related("cuentas_vinculadas")
            .order_by("codigo")
        )

    def create(self, request, *args, **kwargs):
        try:
            codigo = request.data.get("codigo")
            if not codigo:
                return Response({"error": "Codigo is required"}, status=status.HTTP_400_BAD_REQUEST)

            resultado = self.service.materializar_catalogo_niif(codigo)

            serializer = CatalogoMaestroNIIFDetailSerializer(
                resultado, context={"request": request}
            )
            return Response(serializer.data, status=status.HTTP_201_CREATED)
        except Exception as e:
            return self.handle_service_error(e)

    @action(detail=False, methods=["get"], url_path="buscar-por-tipo")
    def buscar_por_tipo(self, request):
        try:
            tipo = request.query_params.get("tipo", None)
            search = request.query_params.get("search", "").strip()
            nivel = request.query_params.get("nivel", None)

            if not tipo:
                return Response(
                    {"error": 'El parámetro "tipo" es requerido'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            resultados = self.service.buscar_catalogo_niif_por_tipo(
                tipo=tipo, search=search, nivel=nivel
            )

            return Response(resultados, status=status.HTTP_200_OK)
        except Exception as e:
            return self.handle_service_error(e)


class PeriodoContableViewSet(ServiceErrorMixin, ContabilidadServiceMixin, BaseModelViewSet):
    """
    ViewSet para PeriodoContable.
    [ARCHITECTURE v3.5]
    """

    permission_classes = [IsAdminOrReadOnly]
    pagination_class = StandardResultsSetPagination
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_fields = ["estado", "periodo"]
    search_fields = ["periodo", "observaciones"]
    ordering_fields = ["periodo", "fecha_inicio", "fecha_fin", "created_at"]
    ordering = ["-periodo"]

    def get_serializer_class(self):
        if self.action in ["retrieve", "render_offcanvas_editar", "render_offcanvas_detalle"]:
            return PeriodoContableDetailSerializer
        return PeriodoContableListSerializer

    def get_queryset(self):
        if self.action == "list":
            return PeriodoContableSelector.get_qs_list().order_by("-periodo")
        elif self.action == "retrieve":
            return PeriodoContableSelector.get_qs_detail()
        return self.get_mutation_queryset(PeriodoContable, "periodo", "estado")

    @action(detail=False, methods=["post"], url_path="dt")
    def dt(self, request):
        """
        DataTables 3.x server-side (mismo patron ya validado en Ventas/
        Bancos/Facturas/Clientes/Proveedores/Compras/Gastos/Empleados/
        Proyectos/Inventario/Contabilidad -- ver
        docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md). Reemplaza
        PeriodoContableTable/PeriodoContableTableView (django-tables2,
        retirados). "Cerrado Por" se omite -- PERIODO_LIST_FIELDS/
        PeriodoContableListSerializer no exponen cerrado_por (solo
        PeriodoContableDetailSerializer), trim deliberado igual que otras
        migraciones de esta pasada.
        """
        base_qs = PeriodoContableSelector.get_qs_list()

        spec = DataTableSpec(
            fields_map={
                0: "periodo",
                1: "fecha_inicio",
                2: "fecha_fin",
                3: "estado",
                4: "fecha_cierre",
            },
            search_fields=["periodo", "observaciones"],
            base_qs=base_qs,
            serializer=PeriodoContableListSerializer,
            column_filters={
                0: ColumnFilter("periodo", ColumnFilterType.ICONTAINS),
                1: ColumnFilter("fecha_inicio", ColumnFilterType.DATE_RANGE),
                3: ColumnFilter("estado", ColumnFilterType.EXACT),
            },
        )
        return DataTableServer(spec).handle(request)

    def create(self, request, *args, **kwargs):
        try:
            resultado = self.service.crear_periodo(request.data)
            periodo = PeriodoContableSelector.get_qs_detail().get(id=resultado["id"])
            serializer = PeriodoContableDetailSerializer(periodo, context={"request": request})
            return Response(serializer.data, status=status.HTTP_201_CREATED)
        except Exception as e:
            return self.handle_service_error(e)

    def update(self, request, *args, **kwargs):
        try:
            periodo_identifier = kwargs.get("uuid") or kwargs.get("pk")
            periodo = get_periodo_by_identifier(periodo_identifier)
            resultado = self.service.actualizar_periodo(
                periodo.id, request.data, cerrado_por=PerfilCRUDService.perfil_de(request.user)
            )
            periodo = PeriodoContableSelector.get_qs_detail().get(id=resultado["id"])
            serializer = PeriodoContableDetailSerializer(periodo, context={"request": request})
            return Response(serializer.data)
        except Exception as e:
            return self.handle_service_error(e)

    def destroy(self, request, *args, **kwargs):
        try:
            periodo_identifier = kwargs.get("uuid") or kwargs.get("pk")
            periodo = get_periodo_by_identifier(periodo_identifier)
            self.service.eliminar_periodo(periodo.id)
            return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return self.handle_service_error(e)

    @action(detail=True, methods=["post"], url_path="cerrar")
    def cerrar(self, request, **kwargs):
        """POST /periodos-contables/{uuid}/cerrar/ — Cierra un periodo ABIERTO."""
        try:
            periodo_identifier = kwargs.get("uuid") or kwargs.get("pk")
            periodo = get_periodo_by_identifier(periodo_identifier)
            resultado = self.service.cerrar_periodo(
                periodo.id, request.data, cerrado_por=PerfilCRUDService.perfil_de(request.user)
            )
            periodo_obj = PeriodoContableSelector.get_qs_detail().get(id=resultado["id"])
            serializer = PeriodoContableDetailSerializer(periodo_obj, context={"request": request})
            return Response(serializer.data)
        except Exception as e:
            return self.handle_service_error(e)

    @extend_schema(request=ReaperturaPeriodoSerializer, responses=PeriodoContableDetailSerializer)
    @action(detail=True, methods=["post"], url_path="reabrir", permission_classes=[IsAdminRole])
    def reabrir(self, request, **kwargs):
        """POST /periodos-contables/{uuid}/reabrir/ — Reapertura auditada (solo ADMIN, con motivo)."""
        try:
            periodo_identifier = kwargs.get("uuid") or kwargs.get("pk")
            periodo = get_periodo_by_identifier(periodo_identifier)
            periodo_service.reabrir(
                periodo.id,
                request.data.get("motivo"),
                usuario=PerfilCRUDService.perfil_de(request.user),
            )
            periodo_obj = PeriodoContableSelector.get_qs_detail().get(id=periodo.id)
            serializer = PeriodoContableDetailSerializer(periodo_obj, context={"request": request})
            return Response(serializer.data)
        except Exception as e:
            return self.handle_service_error(e)

    @extend_schema(responses=OpenApiTypes.OBJECT)
    @action(detail=True, methods=["get"], url_path="informe", permission_classes=[IsAuthenticated])
    def informe(self, request, **kwargs):
        """
        GET /periodos-contables/{uuid}/informe/ — Estado del informe al fin del periodo: definitivo o preliminar,
        excepciones, aprobacion, rotulos y los pagos cuya fecha difiere del movimiento bancario.
        """
        try:
            periodo = get_periodo_by_identifier(kwargs.get("uuid") or kwargs.get("pk"))
            pagos = informe_service.pagos_con_fecha_distinta(periodo.fecha_fin)
            return Response(
                {**informe_service.naturaleza(periodo.fecha_fin), "pagos_fecha_distinta": pagos}
            )
        except Exception as e:
            return self.handle_service_error(e)

    @extend_schema(request=AprobacionInformeSerializer, responses=PeriodoContableDetailSerializer)
    @action(
        detail=True, methods=["post"], url_path="aprobar-informe", permission_classes=[IsAdminRole]
    )
    def aprobar_informe(self, request, **kwargs):
        """POST /periodos-contables/{uuid}/aprobar-informe/ — Solo ADMIN, periodo cerrado y sin excepciones."""
        try:
            periodo = get_periodo_by_identifier(kwargs.get("uuid") or kwargs.get("pk"))
            informe_service.aprobar(
                periodo.id, request.data, usuario=PerfilCRUDService.perfil_de(request.user)
            )
            return self._detalle_periodo(request, periodo.id)
        except Exception as e:
            return self.handle_service_error(e)

    @extend_schema(request=AnulacionInformeSerializer, responses=PeriodoContableDetailSerializer)
    @action(
        detail=True, methods=["post"], url_path="anular-informe", permission_classes=[IsAdminRole]
    )
    def anular_informe(self, request, **kwargs):
        """POST /periodos-contables/{uuid}/anular-informe/ — Quita la aprobacion (ADMIN, con motivo)."""
        try:
            periodo = get_periodo_by_identifier(kwargs.get("uuid") or kwargs.get("pk"))
            informe_service.anular(
                periodo.id,
                request.data.get("motivo"),
                usuario=PerfilCRUDService.perfil_de(request.user),
            )
            return self._detalle_periodo(request, periodo.id)
        except Exception as e:
            return self.handle_service_error(e)

    def _detalle_periodo(self, request, periodo_id: int) -> Response:
        periodo = PeriodoContableSelector.get_qs_detail().get(id=periodo_id)
        return Response(PeriodoContableDetailSerializer(periodo, context={"request": request}).data)

    @extend_schema(responses=OpenApiTypes.OBJECT)
    @action(
        detail=True, methods=["get"], url_path="vista-reapertura", permission_classes=[IsAdminRole]
    )
    def vista_reapertura(self, request, **kwargs):
        """GET: que documentos pendientes del mes se contabilizarian si se reabre."""
        try:
            periodo_identifier = kwargs.get("uuid") or kwargs.get("pk")
            periodo = get_periodo_by_identifier(periodo_identifier)
            return Response(periodo_service.vista_reapertura(periodo))
        except Exception as e:
            return self.handle_service_error(e)

    @extend_schema(
        methods=["GET"],
        parameters=[OpenApiParameter("anio", OpenApiTypes.INT, required=True)],
        responses=OpenApiTypes.OBJECT,
    )
    @extend_schema(
        methods=["POST"], request=CierreAnualSerializer, responses={201: OpenApiTypes.OBJECT}
    )
    @action(detail=False, methods=["get", "post"], url_path="cierre-anual")
    def cierre_anual(self, request):
        """GET: vista previa (no escribe). POST (ADMIN): genera el asiento de cierre del año."""
        try:
            origen = request.query_params if request.method == "GET" else request.data
            entrada = CierreAnualSerializer(data=origen)
            entrada.is_valid(raise_exception=True)
            anio = entrada.validated_data["anio"]
            if request.method == "GET":
                return Response(CierreAnualService.vista_previa(anio))
            asiento = CierreAnualService.ejecutar(
                anio,
                usuario=PerfilCRUDService.perfil_de(request.user),
                excepcion_conciliacion=entrada.validated_data.get("excepcion_conciliacion", ""),
            )
            return Response(
                {"anio": anio, "uuid": str(asiento.uuid), "numero": asiento.numero},
                status=status.HTTP_201_CREATED,
            )
        except Exception as e:
            return self.handle_service_error(e)

    @extend_schema(exclude=True)
    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/cierre-anual",
    )
    def render_offcanvas_cierre_anual(self, request):
        """HTMX: Vista previa del cierre anual."""
        try:
            entrada = CierreAnualSerializer(
                data={"anio": request.query_params.get("anio") or timezone.localdate().year - 1}
            )
            entrada.is_valid(raise_exception=True)
            previa = CierreAnualService.vista_previa(entrada.validated_data["anio"])
            return Response(
                {
                    "previa": previa,
                    # Solo se ofrece generar si lo que falta admite una excepcion justificada.
                    "puede_generar": all(b.get("autorizable") for b in previa["bloqueos"]),
                },
                template_name="contabilidad/partials/periodo_offcanvas_cierre_anual.html",
            )
        except Exception as e:
            logger.error(f"Error en render_offcanvas_cierre_anual: {e}")
            return Response({"detail": [str(e)]}, status=_status_de_error(e))

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/crear",
    )
    def render_offcanvas_crear(self, request):
        """HTMX: Carga offcanvas de creación."""
        return Response({}, template_name="contabilidad/partials/periodo_offcanvas_form.html")

    @action(
        detail=True,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/editar",
    )
    def render_offcanvas_editar(self, request, **kwargs):
        """HTMX: Carga offcanvas de edición."""
        try:
            periodo_identifier = kwargs.get("uuid") or kwargs.get("pk")
            periodo = get_periodo_by_identifier(periodo_identifier)
            serializer = self.get_serializer(periodo)
            return Response(
                {"periodo": serializer.data},
                template_name="contabilidad/partials/periodo_offcanvas_form.html",
            )
        except Exception as e:
            logger.error(f"Error en render_offcanvas_editar: {e}")
            return Response({"detail": [str(e)]}, status=_status_de_error(e))

    @action(
        detail=True,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/detalle",
    )
    def render_offcanvas_detalle(self, request, **kwargs):
        """HTMX: Carga offcanvas de detalle."""
        try:
            periodo_identifier = kwargs.get("uuid") or kwargs.get("pk")
            periodo = get_periodo_by_identifier(periodo_identifier)
            serializer = self.get_serializer(periodo)
            reapertura = None
            if periodo.estado == "CERRADO" and getattr(request.user, "rol", "") == "ADMIN":
                reapertura = periodo_service.vista_reapertura(periodo)
            informe = informe_service.naturaleza(periodo.fecha_fin)
            informe["pagos"] = informe_service.pagos_con_fecha_distinta(periodo.fecha_fin)
            informe["pagos_otro_mes"] = sum(p["cruza_mes"] for p in informe["pagos"])
            puede_aprobar = (
                periodo.estado == "CERRADO"
                and informe["aprobacion"] != informe_service.VIGENTE
                and not any(
                    e["severidad"] == informe_service.CRITICA for e in informe["excepciones"]
                )
            )
            return Response(
                {
                    "periodo": serializer.data,
                    "reapertura": reapertura,
                    "informe": informe,
                    "es_admin": getattr(request.user, "rol", "") == "ADMIN",
                    "puede_aprobar": puede_aprobar,
                },
                template_name="contabilidad/partials/periodo_offcanvas_detalle.html",
            )
        except Exception as e:
            logger.error(f"Error en render_offcanvas_detalle: {e}")
            return Response({"detail": [str(e)]}, status=_status_de_error(e))


class TipoComprobanteViewSet(ServiceErrorMixin, ContabilidadServiceMixin, BaseModelViewSet):
    """
    ViewSet para TipoComprobante.
    Permite configurar plantillas de comprobantes (CC, RC, NC, etc.) con prefijos y consecutivos.
    """

    permission_classes = [IsAdminOrReadOnly]
    pagination_class = StandardResultsSetPagination
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_fields = ["activa", "codigo"]
    search_fields = ["codigo", "nombre", "prefijo"]
    ordering_fields = ["codigo", "nombre", "prefijo", "consecutivo_actual"]
    ordering = ["codigo"]

    def get_serializer_class(self):
        if self.action == "retrieve":
            return TipoComprobanteDetailSerializer
        return TipoComprobanteListSerializer

    def get_queryset(self):
        if self.action == "list":
            return TipoComprobanteSelector.get_qs_list().order_by("codigo")
        return TipoComprobanteSelector.get_qs_detail().order_by("codigo")

    def create(self, request, *args, **kwargs):
        try:
            payload = request.data.copy()

            # TODO: Mover a Business Service si hay lógica compleja
            comprobante = TipoComprobante.objects.create(**payload)

            serializer = TipoComprobanteDetailSerializer(comprobante, context={"request": request})
            return Response(serializer.data, status=status.HTTP_201_CREATED)
        except Exception as e:
            return self.handle_service_error(e)

    def update(self, request, *args, **kwargs):
        try:
            instance = self.get_object()
            serializer = self.get_serializer(instance, data=request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            serializer.save()
            return Response(serializer.data)
        except Exception as e:
            return self.handle_service_error(e)


class DocumentosPendientesViewSet(ServiceErrorMixin, ContabilidadServiceMixin, BaseModelViewSet):
    """
    Documentos pendientes de contabilizar + endpoint de asignacion manual On-Demand.

    GET  /api/v1/contabilidad/pendientes/                      -> lista unificada
    GET  /api/v1/contabilidad/pendientes/render-offcanvas/     -> offcanvas HTMX
    POST /api/v1/contabilidad/pendientes/contabilizar-manual/  -> genera asiento
    """

    permission_classes = [IsAdminOrReadOnly]
    pagination_class = None
    http_method_names = ["get", "post", "head", "options"]

    # POST solo existe para la accion contabilizar-manual; la lista no se crea por API.
    @extend_schema(exclude=True)
    def create(self, request, *args, **kwargs):
        raise MethodNotAllowed(request.method)

    def get_serializer_class(self):
        return DocumentoPendienteSerializer

    def get_queryset(self):
        return AsientoContable.objects.none()

    def _construir_pendientes(self):
        """
        Lista unificada de documentos pendientes de contabilizar (Factura +
        DocumentoSoporte + Devengo + movimientos de Inventario) -- mezcla 4
        modelos de 4 apps distintas en una lista Python de dicts YA
        materializada, no un QuerySet (ver docstring de dt() para el porque
        esto no pasa por DataTableServer). Extraido de list() para
        reutilizarse tambien en dt() sin duplicar la logica de construccion.
        """
        resultado = []

        for f in qs_facturas_pendientes():
            es_venta = getattr(f, "naturaleza", "") == "VENTA"
            fecha = f.fecha_emision
            if hasattr(fecha, "date"):
                fecha = fecha.date()
            resultado.append(
                {
                    "tipo_doc": "FACTURA",
                    "app_label": "facturas",
                    "modelo": "Factura",
                    "documento_id": f.id,
                    "numero": f.numero,
                    "fecha": str(fecha),
                    "tercero_nit": f.receptor_nit if es_venta else f.emisor_nit,
                    "tercero_nombre": f.receptor_razon_social
                    if es_venta
                    else f.emisor_razon_social,
                    "subtotal": str(f.subtotal),
                    "impuestos": str(f.impuestos),
                    "total": str(f.total),
                    "estado": f.estado,
                    "modalidad_iva": f.modalidad_iva,
                    "bloqueo": motivo_bloqueo_modalidad_iva(f) or "",
                }
            )

        for g in qs_gastos_pendientes():
            resultado.append(
                {
                    "tipo_doc": "GASTO",
                    "app_label": "gastos",
                    "modelo": "DocumentoSoporte",
                    "documento_id": g.id,
                    "numero": g.numero_documento,
                    "fecha": str(g.fecha),
                    "tercero_nit": g.proveedor.numero_documento,
                    "tercero_nombre": g.proveedor.razon_social,
                    "subtotal": str(g.subtotal),
                    "impuestos": str(g.total_retefuente + g.total_reteica),
                    "total": str(g.total),
                    "estado": "ACTIVO",
                }
            )

        for n in qs_nominas_pendientes():
            resultado.append(
                {
                    "tipo_doc": "NOMINA",
                    "app_label": "empleados",
                    "modelo": "Devengo",
                    "documento_id": n.id,
                    "numero": f"{n.periodo_mes}",
                    "fecha": str(n.fecha_pago),
                    "tercero_nit": n.empleado.numero_documento,
                    "tercero_nombre": f"{n.empleado.primer_nombre} {n.empleado.primer_apellido}",
                    "subtotal": str(n.neto_pagar),
                    "impuestos": "0.00",
                    "total": str(n.neto_pagar),
                    "estado": "ACTIVO",
                }
            )

        for item in qs_inventario_movimientos_recientes_pendientes():
            cantidad = _decimal_from_value(item.get("cantidad"))
            valor = _decimal_from_value(item.get("valor_costo"))
            total = (cantidad * valor).quantize(Decimal("0.01"))
            fecha = _date_from_timeline(item.get("fecha"))
            resultado.append(
                {
                    "tipo_doc": "INVENTARIO",
                    "app_label": "inventario",
                    "modelo": item.get("modelo_origen"),
                    "documento_id": item.get("documento_id"),
                    "numero": item.get("referencia") or item.get("uuid"),
                    "fecha": str(fecha) if fecha else "",
                    "tercero_nit": "N/A",
                    "tercero_nombre": item.get("item_nombre")
                    or item.get("modulo_origen")
                    or "Movimiento de inventario",
                    "subtotal": str(total),
                    "impuestos": "0.00",
                    "total": str(total),
                    "estado": item.get("tipo_accion_display") or "ACTIVO",
                }
            )

        return resultado

    def list(self, request, *args, **kwargs):
        return Response(self._construir_pendientes(), status=status.HTTP_200_OK)

    @action(detail=False, methods=["post"], url_path="dt")
    def dt(self, request):
        """
        DataTables 3.x server-side, pero MANUAL (no via
        apps/shared/datatable.py::DataTableServer/DataTableSpec, que asume
        un QuerySet real de un solo modelo) -- _construir_pendientes()
        mezcla 4 modelos de 4 apps distintas (Factura/DocumentoSoporte/
        Devengo/movimientos de Inventario) en una lista Python de dicts ya
        materializada, sin fuente unica. Reemplaza el Tabulator client-side
        de pendiente_list.js (traia TODOS los pendientes en un solo GET sin
        paginacion/busqueda server-side -- filtraba y ordenaba 100% en el
        navegador). Busqueda/filtro/orden/paginado se aplican en Python
        sobre la lista ya construida, DataTables solo ve el contrato
        {draw, recordsTotal, recordsFiltered, data}.
        """

        body = request.data if hasattr(request, "data") else {}
        draw = int(body.get("draw", 0) or 0)
        start = int(body.get("start", 0) or 0)
        length = int(body.get("length", 10) or 10)
        search_value = ((body.get("search") or {}).get("value") or "").strip().lower() or None
        columns = body.get("columns") or []
        tipo_doc = None
        if len(columns) > 0:
            tipo_doc = ((columns[0].get("search") or {}).get("value") or "").strip() or None

        filas = self._construir_pendientes()
        records_total = len(filas)

        if tipo_doc:
            filas = [f for f in filas if f.get("tipo_doc") == tipo_doc]
        if search_value:
            filas = [
                f
                for f in filas
                if search_value in (f.get("numero") or "").lower()
                or search_value in (f.get("tercero_nombre") or "").lower()
            ]
        records_filtered = len(filas)

        # Los valores en `filas` son strings (fecha/numeros ya pasados por
        # str() en _construir_pendientes) -- el Tabulator client-side viejo
        # los ordenaba con sorter:'number'/'date' explicito; aqui se
        # replica convirtiendo antes de ordenar (un sort lexicografico crudo
        # rompe "9.00" > "10.00").
        NUMERIC_FIELDS = {"subtotal", "impuestos", "total"}
        ORDER_FIELDS = {1: "numero", 2: "fecha", 4: "subtotal", 5: "impuestos", 6: "total"}
        order = body.get("order") or []
        if order and filas:
            field = ORDER_FIELDS.get(order[0].get("column"))
            if field:
                if field in NUMERIC_FIELDS:

                    def key_fn(f):
                        return Decimal(f.get(field) or "0")
                elif field == "fecha":

                    def key_fn(f):
                        return f.get(field) or ""
                else:

                    def key_fn(f):
                        return (f.get(field) or "").lower()

                filas = sorted(filas, key=key_fn, reverse=(order[0].get("dir") == "desc"))

        # DocumentoPendienteSerializer (declarado en get_serializer_class) NO
        # se usa aqui a proposito -- su DateField() no tolera el `fecha` como
        # string vacio que emiten las filas de INVENTARIO (ver
        # _construir_pendientes), y list() ya devolvia los dicts crudos
        # directamente sin pasar por ese serializer. Mismo criterio aqui.
        page = filas[start : start + length] if length > 0 else filas
        return Response(
            {
                "draw": draw,
                "recordsTotal": records_total,
                "recordsFiltered": records_filtered,
                "data": page,
            }
        )

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas",
    )
    def render_offcanvas_contabilizar(self, request):
        app_label = request.query_params.get("app", "")
        modelo = request.query_params.get("modelo", "")
        documento_id_str = request.query_params.get("id", "")

        if not all([app_label, modelo, documento_id_str]):
            return Response(
                {"error": "Parametros app, modelo e id son requeridos."},
                status=status.HTTP_400_BAD_REQUEST,
                template_name="core/partials/api_error.html",
            )
        try:
            documento_id = int(documento_id_str)
        except ValueError:
            return Response(
                {"error": "id debe ser entero."},
                status=status.HTTP_400_BAD_REQUEST,
                template_name="core/partials/api_error.html",
            )

        doc = get_documento_pendiente(app_label, modelo, documento_id)
        if not doc:
            return Response(
                {"error": "Documento no encontrado o ya contabilizado."},
                status=status.HTTP_404_NOT_FOUND,
                template_name="core/partials/api_error.html",
            )

        _cero = Decimal("0.00")
        if app_label == "facturas":
            es_venta = getattr(doc, "naturaleza", "") == "VENTA"
            fecha = doc.fecha_emision
            if hasattr(fecha, "date"):
                fecha = fecha.date()
            _retefuente = Decimal(str(getattr(doc, "retefuente", _cero) or _cero))
            _reteica = Decimal(str(getattr(doc, "reteica", _cero) or _cero))
            _impuestos = Decimal(str(doc.impuestos))
            _iva = max(_cero, _impuestos - _retefuente - _reteica)
            ctx = {
                "app_label": app_label,
                "modelo": modelo,
                "documento_id": documento_id,
                "numero": doc.numero,
                "fecha": fecha,
                "subtotal": doc.subtotal,
                "impuestos": _impuestos,
                "total": doc.total,
                "iva_generado": _iva,
                "retefuente": _retefuente,
                "reteica": _reteica,
                "reteiva": _cero,
                "tercero_nit": doc.receptor_nit if es_venta else doc.emisor_nit,
                "tercero_nombre": doc.receptor_razon_social
                if es_venta
                else doc.emisor_razon_social,
            }
        elif app_label == "empleados":
            ctx = {
                "app_label": app_label,
                "modelo": modelo,
                "documento_id": documento_id,
                "numero": doc.periodo_mes,
                "fecha": doc.fecha_pago,
                "subtotal": doc.neto_pagar,
                "impuestos": _cero,
                "iva_generado": _cero,
                "retefuente": _cero,
                "reteica": _cero,
                "reteiva": _cero,
                "total": doc.neto_pagar,
                "tercero_nit": doc.empleado.numero_documento,
                "tercero_nombre": f"{doc.empleado.primer_nombre} {doc.empleado.primer_apellido}",
            }
        elif app_label == "inventario":
            cantidad = _decimal_from_value(doc.get("cantidad"))
            valor = _decimal_from_value(doc.get("valor_costo"))
            total = (cantidad * valor).quantize(Decimal("0.01"))
            fecha = _date_from_timeline(doc.get("fecha"))
            ctx = {
                "app_label": app_label,
                "modelo": modelo,
                "documento_id": documento_id,
                "numero": doc.get("referencia") or doc.get("uuid"),
                "fecha": fecha,
                "subtotal": total,
                "impuestos": _cero,
                "iva_generado": _cero,
                "retefuente": _cero,
                "reteica": _cero,
                "reteiva": _cero,
                "total": total,
                "tercero_nit": "N/A",
                "tercero_nombre": doc.get("item_nombre")
                or doc.get("modulo_origen")
                or "Movimiento de inventario",
            }
        else:
            # Pull Model v3.7.1 (ADR-001): retefuente/reteica ya no son campos
            # directos del documento -- se leen desde Contabilidad.Retencion via
            # las properties total_retefuente/total_reteica (ver DocumentoSoporte).
            _retefuente = Decimal(str(doc.total_retefuente or _cero))
            _reteica = Decimal(str(doc.total_reteica or _cero))
            ctx = {
                "app_label": app_label,
                "modelo": modelo,
                "documento_id": documento_id,
                "numero": doc.numero_documento,
                "fecha": doc.fecha,
                "subtotal": doc.subtotal,
                "impuestos": _retefuente + _reteica,
                "iva_generado": _cero,
                "retefuente": _retefuente,
                "reteica": _reteica,
                "reteiva": _cero,
                "total": doc.total,
                "tercero_nit": doc.proveedor.numero_documento,
                "tercero_nombre": doc.proveedor.razon_social,
            }

        # Obtener tipos de comprobante activos v3.6
        ctx["tipos_comprobante"] = TipoComprobante.objects.filter(activa=True).only(
            "id", "codigo", "nombre", "prefijo", "consecutivo_actual"
        )

        # Obtener periodos contables abiertos utilizables para contabilización v3.8
        ctx["periodos_disponibles"] = qs_periodos_disponibles()

        # Obtener sugerencias de cuentas basadas en reglas v3.6
        if app_label == "facturas":
            tipo_tx = "VENTA_FACTURA"
        elif app_label == "empleados":
            tipo_tx = "NOMINA_LIQUIDACION"
        elif app_label == "inventario":
            if modelo == "HistorialServicio":
                tipo_tx = "VENTA_FACTURA"
            else:
                tipo_accion = str(doc.get("tipo_accion", ""))
                tipo_tx = (
                    "COMPRA_INVENTARIO"
                    if tipo_accion.startswith("ENTRADA")
                    else "SALIDA_INVENTARIO_VENTA"
                )
        else:
            tipo_tx = "COMPRA_GASTO"

        reglas = ReglaContable.objects.filter(tipo_transaccion=tipo_tx, activo=True).only(
            "concepto", "cuenta_codigo"
        )

        sugerencias = []
        for r in reglas:
            cuenta = CuentaContable.objects.filter(codigo=r.cuenta_codigo).only("nombre").first()
            sugerencias.append(
                {
                    "concepto": r.concepto,
                    "cuenta_codigo": r.cuenta_codigo,
                    "cuenta_nombre": cuenta.nombre if cuenta else "Cuenta no encontrada",
                }
            )
        ctx["sugerencias_puc"] = sugerencias

        # ── Auto-Inferencia de Plantilla (Motor Fase 3 v3.17.0) ──────────────────
        # Mapeo tipo_tx (TipoTransaccion.value) -> tipo_motor (VENTA/COMPRA/GASTO/NOMINA)
        _TIPO_A_MOTOR = {
            "VENTA_FACTURA": "VENTA",
            "VENTA_NOTA_CREDITO": "VENTA",
            "VENTA_NOTA_DEBITO": "VENTA",
            "SALIDA_INVENTARIO_VENTA": "VENTA",
            "RECAUDO_CLIENTE": "VENTA",
            "COMPRA_GASTO": "COMPRA",
            "COMPRA_NOTA_CREDITO": "COMPRA",
            "COMPRA_INVENTARIO": "COMPRA",
            "ACTIVO_FIJO_COMPRA": "COMPRA",
            "PAGO_PROVEEDOR": "COMPRA",
            "INVENTARIO_COSTO_VENTA": "GASTO",
            "BAJA_INVENTARIO": "GASTO",
            "AJUSTE_INVENTARIO": "GASTO",
            "NOMINA_LIQUIDACION": "NOMINA",
            "NOMINA_PROVISION": "NOMINA",
            "NOMINA_PAGO": "NOMINA",
            "NOMINA_RETIRO": "NOMINA",
        }
        tipo_motor = _TIPO_A_MOTOR.get(tipo_tx, "")
        # Abrir el formulario NO crea nada: contabilizar es manual. Si el tipo de documento aun no
        # tiene plantilla activa solo se le avisa al usuario, que decide si crear una desde este
        # documento (POST plantillas-contables/sugerir-desde-documento/) o poner las cuentas a mano.
        ctx["requiere_revision_plantilla"] = False
        ctx["plantilla_sugerida_uuid"] = ""
        ctx["sin_plantilla_activa"] = bool(
            tipo_motor and not PlantillaContableSelector.obtener_motor_plantilla(tipo_motor)
        )  # hay alguna activa del tipo, de cualquier clase

        return Response(
            ctx,
            template_name="contabilidad/partials/pendiente_offcanvas_contabilizar.html",
        )

    @action(detail=False, methods=["post"], url_path="contabilizar-manual")
    def contabilizar_manual(self, request):
        serializer = ContabilizarManualInputSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        data = serializer.validated_data

        try:
            dto = ComprobanteManualDTO(
                fecha=data["fecha"],
                descripcion=data["descripcion"],
                app_label=data["app_label"],
                modelo=data["modelo"],
                documento_id=data["documento_id"],
                documento_numero=data["documento_numero"],
                tipo_comprobante_id=data["tipo_comprobante_id"],
                periodo_uuid=str(data["periodo_uuid"]),
                lineas=[
                    LineaManual(
                        cuenta_codigo=linea["cuenta_codigo"],
                        debe=Decimal(str(linea.get("debe", 0))),
                        haber=Decimal(str(linea.get("haber", 0))),
                        descripcion=linea.get("descripcion", ""),
                        tercero_nit=linea.get("tercero_nit", ""),
                        tercero_razon_social=linea.get("tercero_razon_social", ""),
                    )
                    for linea in data["lineas"]
                ],
            )
            perfil = PerfilCRUDService.perfil_de(request.user)
            resultado = self.service.contabilizar_documento_manual(dto, creado_por=perfil)
            self.service.marcar_aprobador(resultado["id"], perfil)
            return Response(resultado, status=status.HTTP_201_CREATED)
        except Exception as e:
            return self.handle_service_error(e)


class ConfiguracionRetencionesViewSet(ServiceErrorMixin, BaseModelViewSet):
    """
    ViewSet para ConfiguracionRetenciones (v3.7.1).
    Gestiona configuración de tasas de retención por tercero.
    """

    queryset = ConfiguracionRetenciones.objects.none()
    permission_classes = [IsAdminOrReadOnly]
    pagination_class = StandardResultsSetPagination
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_fields = ["tipo_tercero", "tipo_retencion", "naturaleza", "activa"]
    search_fields = ["nit_tercero", "tipo_tercero"]
    ordering_fields = ["tipo_tercero", "nit_tercero", "tipo_retencion"]
    ordering = ["tipo_tercero", "nit_tercero"]
    # WARNING: [ARQ-A1] lookup_field='uuid' se hereda de BaseModelViewSet — no
    # redeclarar con 'id' (exponia la PK entera en la URL, AGENTS.md §25.1).

    def get_queryset(self):
        """Retorna queryset optimizado para ConfiguracionRetenciones."""
        return ConfiguracionRetenciones.objects.select_related("cuenta_retencion").only(
            "id",
            "uuid",
            "tipo_tercero",
            "nit_tercero",
            "tipo_retencion",
            "porcentaje_por_defecto",
            "activa",
            "naturaleza",
            "created_at",
            "cuenta_retencion__uuid",
            "cuenta_retencion__codigo",
            "cuenta_retencion__nombre",
        )

    def get_serializer_class(self):
        """Selecciona serializer según acción."""
        if self.action == "retrieve":
            return ConfiguracionRetencionesDetailSerializer
        return ConfiguracionRetencionesListSerializer

    def perform_create(self, serializer):
        """Crea el registro."""
        serializer.save()


class RetencionViewSet(ServiceErrorMixin, BaseModelViewSet):
    """
    ViewSet para Retencion (v3.7.1).
    Gestiona registros de retenciones aplicadas a documentos.

    Pull Model: Las retenciones se vinculan a documentos en otras apps
    vía (documento_origen_app, documento_origen_modelo, documento_origen_id).
    """

    queryset = Retencion.objects.none()
    permission_classes = [IsAdminOrReadOnly]
    pagination_class = StandardResultsSetPagination
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_fields = [
        "tipo",
        "naturaleza",
        "reversada",
        "documento_origen_app",
        "documento_origen_modelo",
    ]
    search_fields = ["uuid", "documento_origen_app", "documento_origen_modelo"]
    ordering_fields = ["tipo", "monto", "created_at"]
    ordering = ["-created_at"]
    lookup_field = "uuid"

    def get_queryset(self):
        """Retorna queryset optimizado para Retencion."""
        qs = Retencion.objects.select_related("configuracion", "asiento_contable").only(
            "id",
            "uuid",
            "tipo",
            "porcentaje",
            "base",
            "monto",
            "naturaleza",
            "documento_origen_app",
            "documento_origen_modelo",
            "documento_origen_id",
            "reversada",
            "created_at",
            "configuracion__id",
            "configuracion__tipo_tercero",
            "asiento_contable__uuid",
            "asiento_contable__numero",
            "asiento_contable__fecha",
        )
        # Ejercicios anuales (H6): el listado (list/dt) se filtra por el periodo de trabajo usando
        # la fecha del asiento -- misma fecha de negocio que el F-350 -- con respaldo a `created_at`
        # cuando la retencion aun no se ha contabilizado. El detalle por uuid (retrieve) NO se filtra:
        # se puede abrir una retencion de otro año.
        if self.action != "retrieve":
            from apps.core.ejercicios import aplicar_ejercicio

            qs = aplicar_ejercicio(qs, "asiento_contable__fecha", respaldo="created_at")
        return qs

    def get_serializer_class(self):
        """Selecciona serializer según acción."""
        if self.action == "retrieve":
            return RetencionDetailSerializer
        return RetencionListSerializer

    @action(detail=False, methods=["post"], url_path="dt")
    def dt(self, request):
        """
        DataTables 3.x server-side (mismo patron ya validado en Ventas/
        Bancos/Facturas/Clientes/Proveedores/Compras/Gastos/Empleados/
        Proyectos/Inventario/Contabilidad -- ver
        docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md). Reemplaza
        RetencionTable/RetencionTableView (django-tables2, retirados).
        Solo lectura -- las retenciones se generan via Pull Model
        (RetencionesService). base_qs reutiliza get_queryset() (mismo
        scoping que ya usa "list").
        """
        base_qs = self.get_queryset()

        spec = DataTableSpec(
            fields_map={
                0: "tipo",
                1: "naturaleza",
                2: "porcentaje",
                3: "monto",
                5: "reversada",
                6: "created_at",
            },
            search_fields=["uuid", "documento_origen_app", "documento_origen_modelo"],
            base_qs=base_qs,
            serializer=RetencionListSerializer,
            column_filters={
                0: ColumnFilter("tipo", ColumnFilterType.EXACT),
                1: ColumnFilter("naturaleza", ColumnFilterType.EXACT),
                3: ColumnFilter("monto", ColumnFilterType.NUMBER_RANGE),
                5: ColumnFilter("reversada", ColumnFilterType.EXACT),
                6: ColumnFilter("created_at", ColumnFilterType.DATE_RANGE),
            },
        )
        return DataTableServer(spec).handle(request)

    # Solo lectura (C-13): nacen del Pull contable y de la sincronizacion del tercero; crear,
    # editar o borrar a mano descuadra los reportes. POST sigue habilitado solo para `dt/`.
    @extend_schema(exclude=True)
    def create(self, request, *args, **kwargs):
        raise MethodNotAllowed(request.method)

    @extend_schema(exclude=True)
    def update(self, request, *args, **kwargs):
        raise MethodNotAllowed(request.method)

    @extend_schema(exclude=True)
    def partial_update(self, request, *args, **kwargs):
        raise MethodNotAllowed(request.method)

    @extend_schema(exclude=True)
    def destroy(self, request, *args, **kwargs):
        raise MethodNotAllowed(request.method)

    @extend_schema(
        request=ClasificarRetencionesInputSerializer,
        responses=ClasificarRetencionesOutputSerializer,
    )
    @action(detail=False, methods=["post"], url_path="clasificar", permission_classes=[IsAdminRole])
    def clasificar(self, request):
        """
        POST /api/v1/contabilidad/retenciones/clasificar/
        Asigna el concepto de la retención en la fuente (honorarios, servicios, compras...) a un lote, por
        `uuids` o por tarifa (`porcentaje`, con rango de fechas opcional). Solo cambia `concepto`; ADMIN.
        """
        entrada = ClasificarRetencionesInputSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        d = entrada.validated_data
        n = RetencionesService.clasificar_retenciones(
            d["concepto"],
            uuids=[str(u) for u in d["uuids"]] if d.get("uuids") else None,
            porcentaje=d.get("porcentaje"),
            naturaleza=d["naturaleza"],
            fecha_inicio=d.get("fecha_inicio"),
            fecha_fin=d.get("fecha_fin"),
            solo_sin_clasificar=d["solo_sin_clasificar"],
        )
        return Response({"actualizadas": n}, status=status.HTTP_200_OK)

    @action(detail=False, methods=["get"], url_path="obtener-por-tercero")
    def obtener_por_tercero(self, request):
        """
        GET /api/v1/contabilidad/retenciones/obtener-por-tercero/?nit=&tipo_tercero=&naturaleza=

        Obtiene configuración de retenciones para un tercero específico.
        Soporta fallback a defaults si no existe configuración específica.

        Query params:
        - nit: NIT del tercero (normalizado)
        - tipo_tercero: CLIENTE, PROVEEDOR, EMPLEADO
        - naturaleza: VENTA, COMPRA (default: VENTA)

        Returns:
            {
                'aplica_retefuente': bool,
                'retefuente_porcentaje': Decimal,
                'aplica_reteica': bool,
                'reteica_porcentaje': Decimal,
                'aplica_reteiva': bool,
                'reteiva_porcentaje': Decimal,
            }
        """
        nit = request.query_params.get("nit")
        tipo_tercero = request.query_params.get("tipo_tercero", "CLIENTE")
        naturaleza = request.query_params.get("naturaleza", "VENTA")

        if not nit:
            return Response(
                {"error": "missing_nit", "message": "Parámetro nit es obligatorio"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            retenciones = RetencionesService.obtener_retenciones_desde_tercero(
                nit=nit,
                tipo_tercero=tipo_tercero,
                naturaleza=naturaleza,
            )

            # Convertir Decimal a string para JSON
            result = {k: str(v) if isinstance(v, Decimal) else v for k, v in retenciones.items()}

            return Response(result, status=status.HTTP_200_OK)
        except Exception as e:
            logger.exception("Error obteniendo retenciones")
            return Response(
                {"error": "internal_error", "message": str(e)},
                status=_status_de_error(e),
            )

    @action(detail=False, methods=["get"], url_path="obtener-por-documento")
    def obtener_por_documento(self, request):
        """
        GET /api/v1/contabilidad/retenciones/obtener-por-documento/?app=&modelo=&id=

        Obtiene todas las retenciones de un documento específico.

        Query params:
        - app: documento_origen_app (ej: facturas)
        - modelo: documento_origen_modelo (ej: Factura, ItemFactura)
        - id: documento_origen_id (ID del documento)

        Returns:
            [
                {uuid, tipo, porcentaje, monto, ...},
                ...
            ]
        """
        app = request.query_params.get("app")
        modelo = request.query_params.get("modelo")
        doc_id = request.query_params.get("id")

        if not all([app, modelo, doc_id]):
            return Response(
                {
                    "error": "missing_params",
                    "message": "Parámetros app, modelo, id son obligatorios",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not str(doc_id).isdigit():
            return Response(
                {"error": "invalid_id", "message": "El parametro id debe ser numerico."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            retenciones = RetencionesService.listar_retenciones_por_documento(
                documento_origen_app=app,
                documento_origen_modelo=modelo,
                documento_origen_id=int(doc_id),
            )

            serializer = RetencionListSerializer(retenciones, many=True)
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            logger.exception("Error listando retenciones")
            return Response(
                {"error": "internal_error", "message": str(e)},
                status=_status_de_error(e),
            )


class LibroDiarioViewSet(ServiceErrorMixin, ContabilidadServiceMixin, viewsets.ViewSet):
    """
    Libro Diario Contable — Vista Unificada Raw + Procesado (Normatividad PYMES Colombia).

    Código de Comercio Art. 48: Registro cronológico de todas las transacciones.
    Devuelve documentos pendientes + contabilizados con cuentas PUC resueltas.

    GET /api/v1/contabilidad/libro-diario/?periodo=2026-05
    GET /api/v1/contabilidad/libro-diario/?fecha_inicio=2026-05-01&fecha_fin=2026-05-31
    """

    permission_classes = [IsAuthenticated]

    @extend_schema(
        parameters=[
            OpenApiParameter("periodo", str, description="YYYY-MM"),
            OpenApiParameter("fecha_inicio", OpenApiTypes.DATE),
            OpenApiParameter("fecha_fin", OpenApiTypes.DATE),
        ],
        responses=OpenApiTypes.OBJECT,
    )
    def list(self, request, *args, **kwargs):
        periodo_param = request.query_params.get("periodo", "").strip()
        fecha_inicio_str = request.query_params.get("fecha_inicio", "").strip()
        fecha_fin_str = request.query_params.get("fecha_fin", "").strip()

        fecha_inicio = fecha_fin = None

        if periodo_param:
            try:
                año, mes = map(int, periodo_param.split("-"))
                fecha_inicio = date(año, mes, 1)
                fecha_fin = date(año, mes, calendar.monthrange(año, mes)[1])
            except ValueError, IndexError:
                return Response(
                    {"detail": "Formato de periodo invalido. Use YYYY-MM."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        elif fecha_inicio_str and fecha_fin_str:
            try:
                fecha_inicio = date.fromisoformat(fecha_inicio_str)
                fecha_fin = date.fromisoformat(fecha_fin_str)
            except ValueError:
                return Response(
                    {"detail": "Formato de fecha invalido. Use YYYY-MM-DD."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        else:
            from apps.core.ejercicios import rango_ejercicio_activo

            rango = rango_ejercicio_activo()
            if rango:
                fecha_inicio, fecha_fin = rango
            else:
                hoy = date.today()
                fecha_inicio = date(hoy.year, hoy.month, 1)
                fecha_fin = hoy

        resultado = get_libro_diario_periodo(fecha_inicio, fecha_fin)
        serializer = LibroDiarioSerializer(resultado)
        return Response(serializer.data, status=status.HTTP_200_OK)

    @extend_schema(request=OpenApiTypes.OBJECT, responses=OpenApiTypes.OBJECT)
    @action(detail=False, methods=["post"], url_path="dt")
    def dt(self, request):
        """
        DataTables 3.x server-side para el Libro Diario (ver
        docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md). Reemplaza el
        Tabulator client-side de libro_diario_list.js.

        Hallazgo real corregido (pre-existente, descubierto al migrar):
        libro_diario_list.js (v3.7.7, columnas "aligned with
        AsientoContableListSerializer") mandaba `periodo_uuid` al elegir un
        periodo del dropdown, pero list() arriba solo lee `periodo`
        (YYYY-MM) o `fecha_inicio`/`fecha_fin` -- `periodo_uuid` se
        ignoraba en silencio y la vista caia al mes en curso por defecto,
        ignorando la seleccion del usuario. Ademas list()/
        get_libro_diario_periodo() devuelven documentos de 3 extractores
        cross-app (Factura/Gasto/Nomina) con una forma completamente
        distinta a la que las columnas del JS esperaban. Este endpoint
        consulta AsientoContable directo (Codigo de Comercio Art. 48:
        orden cronologico por fecha), que es la fuente que list()/
        get_libro_diario_periodo() NO usan -- no se toca list() ni
        get_libro_diario_periodo() (siguen con cobertura de tests propia
        en test_api_contabilidad.py, y get_libro_diario_periodo() lo usa
        tambien apps/contabilidad/reporting/provider.py).

        periodo_uuid (prioritario) resuelve fecha_inicio/fecha_fin desde
        PeriodoContable; si no viene, usa fecha_inicio/fecha_fin directos;
        si ninguno viene, usa el mes en curso -- los 3 llegan por query
        string en la URL del ajax (parametros de "reporte" de pagina
        completa, no un filtro de columna DataTables). `resumen` viaja
        como campo extra en la misma respuesta (DataTables ignora claves
        fuera de draw/recordsTotal/recordsFiltered/data) -- se calcula
        sobre el queryset filtrado por periodo/estado SIN el termino de
        busqueda libre, igual que el resumen client-side viejo (calculado
        sobre currentData, no sobre las filas ya filtradas por texto).
        """
        periodo_uuid = request.query_params.get("periodo_uuid", "").strip()
        fecha_inicio_str = request.query_params.get("fecha_inicio", "").strip()
        fecha_fin_str = request.query_params.get("fecha_fin", "").strip()
        estado = request.query_params.get("estado", "").strip() or None

        if periodo_uuid:
            periodo = (
                PeriodoContable.objects.filter(
                    uuid=periodo_uuid,
                )
                .only("fecha_inicio", "fecha_fin")
                .first()
            )
            if not periodo:
                return Response(
                    {"detail": "Periodo no encontrado."}, status=status.HTTP_404_NOT_FOUND
                )
            fecha_inicio, fecha_fin = periodo.fecha_inicio, periodo.fecha_fin
        elif fecha_inicio_str and fecha_fin_str:
            try:
                fecha_inicio = date.fromisoformat(fecha_inicio_str)
                fecha_fin = date.fromisoformat(fecha_fin_str)
            except ValueError:
                return Response(
                    {"detail": "Formato de fecha invalido. Use YYYY-MM-DD."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        else:
            from apps.core.ejercicios import rango_ejercicio_activo

            rango = rango_ejercicio_activo()
            if rango:
                fecha_inicio, fecha_fin = rango
            else:
                hoy = date.today()
                fecha_inicio = date(hoy.year, hoy.month, 1)
                fecha_fin = hoy

        base_qs = AsientoContableSelector.get_qs_list().filter(
            fecha__gte=fecha_inicio,
            fecha__lte=fecha_fin,
        )
        if estado:
            base_qs = base_qs.filter(estado=estado)

        from django.db.models import F, Sum

        resumen_total = base_qs.count()
        resumen_cuadrados = base_qs.filter(total_debe=F("total_haber")).count()
        resumen_totales = base_qs.aggregate(
            total_debe=Sum("total_debe"), total_haber=Sum("total_haber")
        )

        spec = DataTableSpec(
            fields_map={0: "numero", 1: "fecha", 3: "estado", 5: "total_debe", 6: "total_haber"},
            search_fields=["numero", "descripcion"],
            base_qs=base_qs,
            serializer=AsientoContableListSerializer,
            column_filters={
                0: ColumnFilter("numero", ColumnFilterType.ICONTAINS),
                3: ColumnFilter("estado", ColumnFilterType.EXACT),
            },
        )
        response = DataTableServer(spec).handle(request)
        response.data["resumen"] = {
            "total_asientos": resumen_total,
            "cuadrados": resumen_cuadrados,
            "descuadrados": resumen_total - resumen_cuadrados,
            "total_debe": str(resumen_totales["total_debe"] or 0),
            "total_haber": str(resumen_totales["total_haber"] or 0),
        }
        return response


class PlantillaContableViewSet(ServiceErrorMixin, ContabilidadServiceMixin, BaseModelViewSet):
    """
    ViewSet para PlantillaContable + LineaPlantilla (Motor Fase 3 v3.16.2).

    GET  /api/v1/contabilidad/plantillas-contables/              -> listado
    GET  /api/v1/contabilidad/plantillas-contables/{uuid}/       -> detalle con lineas
    GET  /api/v1/contabilidad/plantillas-contables/render-offcanvas/crear/
    GET  /api/v1/contabilidad/plantillas-contables/{uuid}/render-offcanvas/editar/
    GET  /api/v1/contabilidad/plantillas-contables/{uuid}/render-offcanvas/detalle/
    POST /api/v1/contabilidad/plantillas-contables/              -> crear plantilla
    PATCH /api/v1/contabilidad/plantillas-contables/{uuid}/      -> actualizar plantilla
    DELETE /api/v1/contabilidad/plantillas-contables/{uuid}/     -> eliminar plantilla
    POST /api/v1/contabilidad/plantillas-contables/{uuid}/lineas/   -> agregar linea
    DELETE /api/v1/contabilidad/plantillas-contables/{uuid}/lineas/{linea_id}/ -> eliminar linea
    """

    permission_classes = [IsAdminOrReadOnly]
    pagination_class = StandardResultsSetPagination
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_fields = ["tipo_transaccion", "activo"]
    search_fields = ["nombre", "tipo_transaccion"]
    ordering_fields = ["tipo_transaccion", "nombre", "activo", "created_at"]
    ordering = ["-activo", "tipo_transaccion"]

    def get_serializer_class(self):
        if self.action in ("retrieve", "render_offcanvas_editar", "render_offcanvas_detalle"):
            return PlantillaContableDetailSerializer
        return PlantillaContableListSerializer

    def get_queryset(self):
        if self.action == "list":
            return PlantillaContableSelector.get_qs_list()
        return PlantillaContableSelector.get_qs_detail()

    @action(detail=True, methods=["post"], url_path="duplicar")
    def duplicar(self, request, uuid=None):
        """Copia la plantilla (con sus lineas) como borrador inactivo para personalizarla."""
        try:
            copia = self.service.duplicar_plantilla(self.get_object().uuid)
            return Response(
                {"uuid": str(copia.uuid), "nombre": copia.nombre},
                status=status.HTTP_201_CREATED,
            )
        except Exception as e:
            return self.handle_service_error(e)

    @action(detail=False, methods=["post"], url_path="sugerir-desde-documento")
    def sugerir_desde_documento(self, request):
        """Arma (o reutiliza) una plantilla BORRADOR con las cuentas que las reglas proponen para
        este documento. Solo la crea el usuario al pedirlo; no queda activa hasta que la revise."""
        try:
            documento_id = int(request.data.get("documento_id"))
        except TypeError, ValueError:
            return Response(
                {"documento_id": "Debe ser el numero del documento."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            plantilla = self.service.inferir_y_crear_plantilla_desde_documento(
                app_label=str(request.data.get("app_label") or ""),
                modelo=str(request.data.get("modelo") or ""),
                documento_id=documento_id,
            )
            return Response(
                {"uuid": str(plantilla.uuid), "nombre": plantilla.nombre},
                status=status.HTTP_201_CREATED,
            )
        except Exception as e:
            return self.handle_service_error(e)

    @action(detail=False, methods=["post"], url_path="dt")
    def dt(self, request):
        """
        DataTables 3.x server-side (mismo patron ya validado en Ventas/
        Bancos/Facturas/Clientes/Proveedores/Compras/Gastos/Empleados/
        Proyectos/Inventario/Contabilidad -- ver
        docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md). Reemplaza
        PlantillaContableTable/PlantillaContableTableView (django-tables2,
        retirados). lineas_count/modo ya son SerializerMethodField en
        PlantillaContableListSerializer, sin anotacion previa necesaria.
        """
        base_qs = PlantillaContableSelector.get_qs_list()

        spec = DataTableSpec(
            fields_map={0: "nombre", 1: "tipo_transaccion", 4: "activo", 5: "created_at"},
            search_fields=["nombre", "tipo_transaccion"],
            base_qs=base_qs,
            serializer=PlantillaContableListSerializer,
            column_filters={
                0: ColumnFilter("nombre", ColumnFilterType.ICONTAINS),
                1: ColumnFilter("tipo_transaccion", ColumnFilterType.EXACT),
                4: ColumnFilter("activo", ColumnFilterType.EXACT),
            },
        )
        return DataTableServer(spec).handle(request)

    def create(self, request, *args, **kwargs):
        data = request.data.copy()
        try:
            plantilla = PlantillaContable(
                nombre=data.get("nombre") or None,
                tipo_transaccion=data.get("tipo_transaccion") or None,
                clase=(data.get("clase") or "").strip(),
                activo=_a_bool(data.get("activo", True)),
            )
            if not plantilla.nombre or not plantilla.tipo_transaccion:
                raise DjangoValidationError(
                    {"nombre": "Nombre y tipo de transaccion son obligatorios."}
                )
            plantilla.full_clean()
            plantilla.save()
            serializer = PlantillaContableDetailSerializer(plantilla)
            return Response(serializer.data, status=status.HTTP_201_CREATED)
        except Exception as e:
            return self.handle_service_error(e)

    def partial_update(self, request, *args, **kwargs):
        plantilla = self.get_object()
        data = request.data
        try:
            if "nombre" in data:
                plantilla.nombre = data["nombre"] or None
            if "tipo_transaccion" in data:
                plantilla.tipo_transaccion = data["tipo_transaccion"] or None
            if "clase" in data:
                plantilla.clase = (data["clase"] or "").strip()
            if "activo" in data:
                plantilla.activo = _a_bool(data["activo"])
            plantilla.full_clean()
            plantilla.save()
            serializer = PlantillaContableDetailSerializer(plantilla)
            return Response(serializer.data)
        except Exception as e:
            return self.handle_service_error(e)

    def destroy(self, request, *args, **kwargs):
        plantilla = self.get_object()
        try:
            plantilla.delete()
            return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return self.handle_service_error(e)

    @action(detail=True, methods=["post"], url_path="lineas")
    def agregar_linea(self, request, **kwargs):
        """POST /plantillas-contables/{uuid}/lineas/ — agrega una LineaPlantilla."""
        plantilla = self.get_object()
        data = request.data
        cuenta_id = data.get("cuenta_contable")
        if not cuenta_id:
            return Response({"detail": "cuenta_contable es obligatorio"}, status=400)
        try:
            cuenta = CuentaContable.objects.filter(id=cuenta_id, activa=True).first()
            if cuenta is None or cuenta.nivel != 6:
                raise DjangoValidationError(
                    {"cuenta_contable": "La cuenta debe existir, estar activa y ser nivel 6."}
                )
            try:
                porcentaje = Decimal(str(data.get("porcentaje_aplicar", "100.00")))
                orden = int(data.get("orden", 1))
            except InvalidOperation, ValueError:
                raise DjangoValidationError(
                    {"porcentaje_aplicar": "Porcentaje u orden no numerico."}
                ) from None
            linea = LineaPlantilla(
                plantilla=plantilla,
                cuenta_contable=cuenta,
                naturaleza=data.get("naturaleza", "DEBE"),
                origen_valor=data.get("origen_valor", "SALDO_BASE"),
                porcentaje_aplicar=porcentaje,
                orden=orden,
                descripcion=data.get("descripcion", ""),
            )
            if not 0 < porcentaje <= 100:
                raise DjangoValidationError(
                    {"porcentaje_aplicar": "El porcentaje debe estar entre 0,01 y 100."}
                )
            linea.full_clean()
            linea.save()
            return Response(LineaPlantillaSerializer(linea).data, status=status.HTTP_201_CREATED)
        except Exception as e:
            return self.handle_service_error(e)

    @action(detail=True, methods=["delete"], url_path=r"lineas/(?P<linea_id>\d+)")
    def eliminar_linea(self, request, linea_id=None, **kwargs):
        """DELETE /plantillas-contables/{uuid}/lineas/{id}/ — elimina una LineaPlantilla."""
        plantilla = self.get_object()
        try:
            linea = LineaPlantilla.objects.get(id=linea_id, plantilla=plantilla)
            linea.delete()
            return Response(status=status.HTTP_204_NO_CONTENT)
        except LineaPlantilla.DoesNotExist:
            return Response({"detail": "Linea no encontrada"}, status=404)
        except Exception as e:
            return self.handle_service_error(e)

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/crear",
    )
    def render_offcanvas_crear(self, request):
        """HTMX: Carga offcanvas de creacion de PlantillaContable."""
        return Response({}, template_name="contabilidad/partials/plantilla_offcanvas_form.html")

    @action(
        detail=True,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/editar",
    )
    def render_offcanvas_editar(self, request, **kwargs):
        """HTMX: Carga offcanvas de edicion."""
        try:
            plantilla = self.get_object()
            serializer = PlantillaContableDetailSerializer(plantilla)
            return Response(
                {"plantilla": serializer.data},
                template_name="contabilidad/partials/plantilla_offcanvas_form.html",
            )
        except Exception as e:
            logger.error("PlantillaContableViewSet.render_offcanvas_editar: %s", e)
            return Response({"error": str(e)}, status=_status_de_error(e))

    @action(
        detail=True,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/detalle",
    )
    def render_offcanvas_detalle(self, request, **kwargs):
        """HTMX: Carga offcanvas de detalle."""
        try:
            plantilla = self.get_object()
            serializer = PlantillaContableDetailSerializer(plantilla)
            return Response(
                {"plantilla": serializer.data},
                template_name="contabilidad/partials/plantilla_offcanvas_detalle.html",
            )
        except Exception as e:
            logger.error("PlantillaContableViewSet.render_offcanvas_detalle: %s", e)
            return Response({"error": str(e)}, status=_status_de_error(e))


# Lista de ViewSets para registro automático en el router
VIEWSETS = [
    (r"cuentas-contables", CuentaContableViewSet, "cuenta-contable"),
    (r"asientos-contables", AsientoContableViewSet, "asiento-contable"),
    (r"movimientos-contables", MovimientoContableViewSet, "movimiento-contable"),
    (r"periodos-contables", PeriodoContableViewSet, "periodo-contable"),
    (r"catalogo-niif", CatalogoMaestroNIIFViewSet, "catalogo-niif"),
    (r"tipos-comprobante", TipoComprobanteViewSet, "tipo-comprobante"),
    (r"pendientes", DocumentosPendientesViewSet, "pendientes"),
    (r"retenciones", RetencionViewSet, "retencion"),
    (r"configuraciones-retenciones", ConfiguracionRetencionesViewSet, "configuracion-retencion"),
    (r"libro-diario", LibroDiarioViewSet, "libro-diario"),
]
