import logging

from django.db import transaction
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import filters, status
from rest_framework.decorators import action
from rest_framework.exceptions import MethodNotAllowed, NotFound
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response

from apps.bancos.api.guardia_pago_proveedor import (
    TIPOS_QUE_PAGAN_PROVEEDOR,
    conciliacion_mueve_pago_a_proveedor,
    respuesta_si_no_es_admin,
    respuesta_si_quita_prestamo_contabilizado,
)
from apps.bancos.api.serializers import (
    AnalizarExtractoInputSerializer,
    AprenderCuentasSerializer,
    AsignarPagoSerializer,
    AuditoriaCobrosClienteQuerySerializer,
    CambiarEstadoSoportePagoSerializer,
    ConfirmarAsociacionCobroSerializer,
    CuentaBancariaSerializer,
    EmparejarClientesSerializer,
    EscanearSoportesPagoSerializer,
    ExtractoBancarioCreateSerializer,
    ExtractoBancarioDetailSerializer,
    ExtractoBancarioListSerializer,
    MovimientoBancarioAplicacionSerializer,
    MovimientoBancarioSugerenciaSerializer,
    RegistrarPrestamoSerializer,
    SincronizacionBancariaSerializer,
    SoportePagoCorreoSerializer,
    TransaccionBancariaConciliarSerializer,
    TransaccionBancariaDetailSerializer,
    TransaccionBancariaListSerializer,
    VincularSoportePagoSerializer,
)
from apps.bancos.models import (
    CuentaBancaria,
    ExtractoBancario,
    MovimientoBancarioAplicacion,
    SincronizacionBancaria,
    SoportePagoCorreo,
    TransaccionBancaria,
)
from apps.bancos.services.analisis_extracto import analizar as analizar_extracto
from apps.bancos.services.api_mixins import (
    CuentaBancariaServiceMixin,
    ExtractoBancarioServiceMixin,
    MovimientoBancarioAplicacionServiceMixin,
    TransaccionBancariaServiceMixin,
)
from apps.bancos.services.auditoria_cobros_service import AuditoriaCobrosService
from apps.bancos.services.cuentas_clientes_service import CuentasClientesService
from apps.bancos.services.emparejamiento_service import EmparejamientoClientesService
from apps.bancos.services.export_service import ExtractoBancarioExportService
from apps.bancos.services.matching_service import BankTransactionMatchingService
from apps.bancos.services.payment_application_service import PaymentApplicationService
from apps.bancos.services.selectors import (
    CuentaBancariaSelector,
    MovimientoBancarioAplicacionSelector,
    TerceroDisplaySelector,
)
from apps.bancos.services.soportes_correo_service import SoportesPagoCorreoService
from apps.core.api.base import BaseModelViewSet
from apps.core.api.mixins import ServiceErrorMixin
from apps.core.api.pagination import StandardResultsSetPagination
from apps.core.api.permissions import IsAdminOrReadOnly, IsOperadorOrAdminOrReadOnly
from apps.core.api.renderers import SafeTemplateHTMLRenderer
from apps.core.datatable import ColumnFilter, ColumnFilterType, DataTableServer, DataTableSpec

logger = logging.getLogger(__name__)

_MAX_EMPAREJAR = 300  # abonos por llamada (cada uno cruza cartera, soportes y clientes)

BANCOS_CHOICES = [
    ("BANCOLOMBIA", "Bancolombia"),
    ("BANCO_BOGOTA", "Banco de Bogota"),
    ("DAVIVIENDA", "Davivienda"),
    ("BBVA", "BBVA"),
    ("OCCIDENTE", "Banco de Occidente"),
    ("POPULAR", "Banco Popular"),
    ("AV_VILLAS", "Banco AV Villas"),
]

TIPOS_CUENTA_CHOICES = [
    ("AHORROS", "Ahorros"),
    ("CORRIENTE", "Corriente"),
]


def _page_size(request, por_defecto: int, maximo: int) -> int:
    """`page_size` de los autocomplete: entero entre 1 y `maximo` (invalido -> por defecto)."""
    try:
        valor = int(request.query_params.get("page_size", por_defecto))
    except TypeError, ValueError:
        return por_defecto
    return max(1, min(valor, maximo))


class CuentaBancariaViewSet(CuentaBancariaServiceMixin, ServiceErrorMixin, BaseModelViewSet):
    """
    ViewSet to manage CuentaBancaria. get_qs_list()/get_qs_detail()
    (BaseServiceMixin) usan el selector con sus propios .only().
    """

    queryset = CuentaBancaria.objects.none()
    serializer_class = CuentaBancariaSerializer
    http_method_names = ["get", "post", "put", "patch", "delete", "head", "options"]
    pagination_class = StandardResultsSetPagination
    parser_classes = [JSONParser, FormParser, MultiPartParser]
    renderer_classes = [JSONRenderer]

    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["nombre", "banco", "numero"]
    ordering_fields = ["nombre", "banco", "created_at"]
    ordering = ["nombre"]
    permission_classes = [IsAdminOrReadOnly]

    def get_queryset(self):
        if not hasattr(self, "action") or self.action is None:
            return CuentaBancaria.objects.none()
        if self.action == "list":
            return self.get_qs_list()
        return self.get_qs_detail()

    @action(detail=False, methods=["post"], url_path="dt")
    def dt(self, request):
        """
        DataTables 3.x server-side (mismo patron ya validado en Ventas --
        gate visual cerrado, ver docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md).
        Reemplaza CuentaBancariaTableView/CuentaBancariaTable (django-tables2,
        retirados). Ver apps/core/datatable.py para el contrato server-side.
        """
        base_qs = CuentaBancariaSelector.get_list()

        spec = DataTableSpec(
            fields_map={0: "nombre", 1: "banco"},
            search_fields=["nombre", "banco", "numero"],
            base_qs=base_qs,
            serializer=CuentaBancariaSerializer,
            column_filters={
                0: ColumnFilter("nombre", ColumnFilterType.ICONTAINS),
                1: ColumnFilter("banco", ColumnFilterType.EXACT),
                2: ColumnFilter("tipo", ColumnFilterType.EXACT),
                3: ColumnFilter("numero", ColumnFilterType.ICONTAINS),
                4: ColumnFilter("activo", ColumnFilterType.EXACT),
            },
        )
        return DataTableServer(spec).handle(request)

    def create(self, request, *args, **kwargs):
        try:
            serializer = CuentaBancariaSerializer(
                data=request.data, context=self.get_serializer_context()
            )
            serializer.is_valid(raise_exception=True)

            cuenta = self.service_crear_cuenta(serializer.validated_data)
            response_serializer = self.get_serializer(cuenta)
            return Response(response_serializer.data, status=status.HTTP_201_CREATED)
        except Exception as e:
            return self.handle_service_error(e)

    def update(self, request, *args, **kwargs):
        try:
            instance = self.get_object()
            serializer = CuentaBancariaSerializer(
                instance, data=request.data, partial=True, context=self.get_serializer_context()
            )
            serializer.is_valid(raise_exception=True)

            cuenta = self.service_editar_cuenta(instance, serializer.validated_data)
            response_serializer = self.get_serializer(cuenta)
            return Response(response_serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return self.handle_service_error(e)

    def destroy(self, request, *args, **kwargs):
        try:
            instance = self.get_object()
            self.service_eliminar_cuenta(instance)
            return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return self.handle_service_error(e)

    @action(detail=True, methods=["post"], url_path="desactivar")
    def desactivar(self, request, uuid=None):
        """B-4: soft delete -- oculta la cuenta sin perder su historial."""
        try:
            instance = self.get_object()
            cuenta = self.service_desactivar_cuenta(instance)
            return Response(self.get_serializer(cuenta).data, status=status.HTTP_200_OK)
        except Exception as e:
            return self.handle_service_error(e)

    @action(detail=True, methods=["post"], url_path="activar")
    def activar(self, request, uuid=None):
        """B-4: reactiva una cuenta previamente desactivada."""
        try:
            instance = self.get_object()
            cuenta = self.service_activar_cuenta(instance)
            return Response(self.get_serializer(cuenta).data, status=status.HTTP_200_OK)
        except Exception as e:
            return self.handle_service_error(e)

    # --- UI / HTMX Offcanvas Actions ---

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/crear",
    )
    def render_offcanvas_crear(self, request):
        """Renders HTMX offcanvas to create a new bank account."""
        context = {
            "mode": "create",
            "bancos": BANCOS_CHOICES,
            "tipos_cuenta": TIPOS_CUENTA_CHOICES,
        }
        return Response(context, template_name="bancos/offcanvas_crear_cuenta.html")

    @action(
        detail=True,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/editar",
    )
    def render_offcanvas_editar(self, request, uuid=None):
        """Renders HTMX offcanvas to edit a bank account."""
        cuenta = self.get_object()
        context = {
            "mode": "edit",
            "instance": cuenta,
            "bancos": BANCOS_CHOICES,
            "tipos_cuenta": TIPOS_CUENTA_CHOICES,
        }
        return Response(context, template_name="bancos/offcanvas_editar_cuenta.html")


class ExtractoBancarioViewSet(ExtractoBancarioServiceMixin, ServiceErrorMixin, BaseModelViewSet):
    """
    ViewSet to manage ExtractoBancario and execute statement processing.
    """

    queryset = ExtractoBancario.objects.none()
    serializer_class = ExtractoBancarioDetailSerializer
    # Sin put/patch: un extracto es el archivo de un mes de una cuenta (cuenta/mes/anio/archivo
    # sostienen la conciliacion); se corrige subiendo otro, no editando. Antes PATCH respondia
    # 200 sin guardar nada (serializer de detalle de solo lectura) y Swagger lo prometia.
    http_method_names = ["get", "post", "delete", "head", "options"]
    pagination_class = StandardResultsSetPagination
    parser_classes = [JSONParser, FormParser, MultiPartParser]
    renderer_classes = [JSONRenderer]

    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["cuenta__nombre", "cuenta__numero"]
    ordering_fields = ["mes", "anio", "procesado", "created_at"]
    ordering = ["-anio", "-mes"]
    permission_classes = [
        IsOperadorOrAdminOrReadOnly
    ]  # OPERADOR sube y procesa extractos; borrarlos: ADMIN

    def get_queryset(self):
        if not hasattr(self, "action") or self.action is None:
            return ExtractoBancario.objects.none()
        if self.action == "list":
            return self.get_qs_list()
        return self.get_qs_detail()

    def get_serializer_class(self):
        if self.action == "list":
            return ExtractoBancarioListSerializer
        if self.action == "create":
            return ExtractoBancarioCreateSerializer
        return ExtractoBancarioDetailSerializer

    @action(detail=False, methods=["post"], url_path="dt")
    def dt(self, request):
        """
        DataTables 3.x server-side (mismo patron ya validado en Ventas/
        Bancos-Cuentas/Facturas/Clientes/Proveedores/Compras/Gastos/
        Empleados/Proyectos/Inventario -- ver
        docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md). Reemplaza
        ExtractoBancarioTable/ExtractoBancarioTableView (django-tables2,
        retirados). Los KPIs de conciliacion (BAN-09) se extraen a
        ExtractoBancarioKpisView (mismo patron ya usado en Ventas/Compras/
        Gastos/Proyectos/Inventario). base_qs reutiliza get_qs_list()
        (mismas anotaciones total_transacciones/tx_conciliadas que ya usa
        "list").
        """
        base_qs = self.get_qs_list()

        spec = DataTableSpec(
            fields_map={0: "cuenta__nombre", 3: "procesado"},
            search_fields=["cuenta__nombre", "cuenta__numero"],
            base_qs=base_qs,
            serializer=ExtractoBancarioListSerializer,
            column_filters={
                0: ColumnFilter("cuenta__nombre", ColumnFilterType.ICONTAINS),
                3: ColumnFilter("procesado", ColumnFilterType.EXACT),
            },
        )
        return DataTableServer(spec).handle(request)

    def create(self, request, *args, **kwargs):
        try:
            serializer = self.get_serializer(data=request.data)
            serializer.is_valid(raise_exception=True)

            extracto = self.service_crear_extracto(serializer.validated_data)
            response_serializer = ExtractoBancarioDetailSerializer(
                extracto, context=self.get_serializer_context()
            )
            return Response(response_serializer.data, status=status.HTTP_201_CREATED)
        except Exception as e:
            return self.handle_service_error(e)

    def get_permissions(self):
        # Borrar un extracto es destructivo: solo ADMIN (subirlo y procesarlo: tambien OPERADOR).
        if self.action == "destroy":
            return [IsAdminOrReadOnly()]
        return super().get_permissions()

    def destroy(self, request, *args, **kwargs):
        try:
            instance = self.get_object()
            forzar = str(
                request.query_params.get("forzar") or request.data.get("forzar") or ""
            ).strip().lower() in ("true", "1", "si", "yes", "on")
            self.service_eliminar_extracto(instance, forzar=forzar)
            return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return self.handle_service_error(e)

    @extend_schema(
        request={"multipart/form-data": AnalizarExtractoInputSerializer},
        responses={200: dict},
    )
    @action(
        detail=False,
        methods=["post"],
        url_path="analizar",
        parser_classes=[MultiPartParser],
    )
    def analizar(self, request):
        """Vista previa de un extracto SIN guardarlo: cuenta, periodo y saldos que trae el archivo y si es
        valido (cuadre, fechas, mes ya cargado, empalme con el mes anterior). La pantalla de carga se
        rellena con esto."""
        try:
            entrada = AnalizarExtractoInputSerializer(data=request.data)
            entrada.is_valid(raise_exception=True)
            archivo = entrada.validated_data["archivo"]
            cuenta = None
            if entrada.validated_data.get("cuenta_uuid"):
                cuenta = CuentaBancaria.objects.filter(
                    uuid=entrada.validated_data["cuenta_uuid"]
                ).first()
            return Response(analizar_extracto(archivo, archivo.name, cuenta))
        except Exception as e:
            return self.handle_service_error(e)

    @action(detail=True, methods=["post"], url_path="procesar")
    def procesar(self, request, uuid=None):
        """
        Importa (XLSX/CSV) -> normaliza -> valida balance -> ingesta transacciones.

        Body opcional: {"forzar": true} -- requerido para reprocesar un
        extracto que ya tiene transacciones conciliadas/con aplicaciones
        (Fase 24, importacion no destructiva).
        """
        try:
            extracto = self.get_object()
            forzar = request.data.get("forzar", False)
            if isinstance(forzar, str):
                # multipart/form: "false" es texto, y bool("false") seria True (borraria conciliaciones)
                forzar = forzar.strip().lower() in ("true", "1", "si", "yes", "on")
            forzar = bool(forzar)
            resultado = self.service_procesar_extracto(extracto, forzar=forzar)
            resultado["message"] = (
                f"Se procesaron {resultado['transacciones_importadas']} transacciones exitosamente."
            )
            return Response(resultado, status=status.HTTP_200_OK)
        except Exception as e:
            return self.handle_service_error(e)

    @action(detail=True, methods=["get"], url_path="exportar", renderer_classes=[JSONRenderer])
    def exportar(self, request, uuid=None):
        """BAN-12: exporta el reporte de conciliacion del extracto (periodo =
        cuenta + mes/anio) a CSV -- fecha/descripcion/tipo/valor/conciliado/
        vinculo resuelto/notas de cada transaccion."""
        from django.http import HttpResponse

        extracto = self.get_object()
        contenido = ExtractoBancarioExportService.generar_csv_conciliacion(extracto)
        nombre_archivo = (
            f"conciliacion_{extracto.cuenta.numero}_{extracto.anio}{extracto.mes:02d}.csv"
        )
        response = HttpResponse(contenido, content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="{nombre_archivo}"'
        return response

    # --- UI / HTMX Offcanvas Actions ---

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/crear",
    )
    def render_offcanvas_crear(self, request):
        """Renders HTMX offcanvas to upload a statement."""
        cuentas = CuentaBancaria.objects.filter().only("id", "uuid", "nombre", "numero")
        context = {
            "cuentas": cuentas,
        }
        return Response(context, template_name="bancos/offcanvas_crear_extracto.html")

    @action(
        detail=True,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/detalle",
    )
    def render_offcanvas_detalle(self, request, uuid=None):
        """Renders HTMX offcanvas displaying details of the statement and transactions."""
        extracto = self.get_object()

        # Pre-cargar transacciones del extracto (Zero Waste)
        transacciones = (
            TransaccionBancaria.objects.filter(extracto=extracto)
            .only(
                "id",
                "uuid",
                "fecha",
                "descripcion",
                "sucursal",
                "dcto",
                "valor",
                "saldo",
                "conciliado",
                "factura_uuid",
                "proveedor_uuid",
                "cliente_uuid",
                "notas_conciliacion",
            )
            .order_by("-fecha", "-created_at")
        )

        # Fase 19: KPI resumido del extracto (ingresos/egresos/neto/pendientes/conciliados).
        from decimal import Decimal

        from django.db.models import Case, Count, DecimalField, F, Q, Sum, Value, When
        from django.db.models.functions import Coalesce

        cero_decimal = Value(Decimal("0.00"), output_field=DecimalField())
        kpis = transacciones.aggregate(
            ingresos=Coalesce(
                Sum(Case(When(valor__gte=0, then="valor"), output_field=DecimalField())),
                cero_decimal,
            ),
            egresos=Coalesce(
                Sum(Case(When(valor__lt=0, then=-1 * F("valor")), output_field=DecimalField())),
                cero_decimal,
            ),
            total=Count("id"),
            conciliadas=Count("id", filter=Q(conciliado=True)),
        )
        kpis["neto"] = kpis["ingresos"] - kpis["egresos"]
        kpis["pendientes"] = kpis["total"] - kpis["conciliadas"]

        # BAN-06/07: resolver nombre/numero real de facturas/proveedores/clientes
        # ya vinculados, en 3 queries bulk (una por tipo) en vez de mostrar el
        # UUID truncado o pedirlo al frontend via los endpoints search-* por TX.
        transacciones = list(transacciones)
        display_map = TerceroDisplaySelector.resolver(
            factura_uuids={t.factura_uuid for t in transacciones if t.factura_uuid},
            proveedor_uuids={t.proveedor_uuid for t in transacciones if t.proveedor_uuid},
            cliente_uuids={t.cliente_uuid for t in transacciones if t.cliente_uuid},
        )
        for t in transacciones:
            t.factura_display = display_map.get(str(t.factura_uuid)) if t.factura_uuid else None
            t.proveedor_display = (
                display_map.get(str(t.proveedor_uuid)) if t.proveedor_uuid else None
            )
            t.cliente_display = display_map.get(str(t.cliente_uuid)) if t.cliente_uuid else None

        context = {
            "extracto": extracto,
            "transacciones": transacciones,
            "kpis": kpis,
        }
        return Response(context, template_name="bancos/offcanvas_detalle_extracto.html")


class TransaccionBancariaViewSet(
    TransaccionBancariaServiceMixin, ServiceErrorMixin, BaseModelViewSet
):
    """
    ViewSet para TransaccionBancaria.
    Lectura: GET list/detail con filtros por extracto_uuid, tipo_movimiento, conciliado.
    Conciliacion: PATCH /conciliar/ para vincular con factura o proveedor.
    Busqueda: GET /search-facturas/ y /search-proveedores/ para autocomplete.
    Mutaciones de datos solo via ETL (action procesar del ExtractoViewSet).
    """

    queryset = TransaccionBancaria.objects.none()
    serializer_class = TransaccionBancariaDetailSerializer
    http_method_names = ["get", "post", "patch", "head", "options"]
    pagination_class = StandardResultsSetPagination
    renderer_classes = [JSONRenderer]

    # tipo_movimiento es @property. Se filtra manualmente en selectors.
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["descripcion", "sucursal", "dcto"]
    ordering_fields = ["fecha", "valor", "saldo", "conciliado", "created_at"]
    ordering = ["-fecha", "-created_at"]
    # Conciliar/aplicar es operativo: ADMIN y OPERADOR; VISOR solo lee.
    permission_classes = [IsOperadorOrAdminOrReadOnly]

    # POST/PATCH quedan habilitados solo para las acciones (conciliar, aplicaciones...):
    # las transacciones nacen del ETL del extracto, nunca por el CRUD generico.
    @extend_schema(exclude=True)
    def create(self, request, *args, **kwargs):
        raise MethodNotAllowed(request.method)

    @extend_schema(exclude=True)
    def update(self, request, *args, **kwargs):
        raise MethodNotAllowed(request.method)

    @extend_schema(exclude=True)
    def partial_update(self, request, *args, **kwargs):
        raise MethodNotAllowed(request.method)

    def get_queryset(self):
        if not hasattr(self, "action") or self.action is None:
            return TransaccionBancaria.objects.none()

        if self.action == "list":
            return self.get_qs_list()
        return self.get_qs_detail()

    def get_serializer_class(self):
        if self.action == "list":
            return TransaccionBancariaListSerializer
        if self.action == "conciliar":
            return TransaccionBancariaConciliarSerializer
        return TransaccionBancariaDetailSerializer

    @action(detail=True, methods=["patch"], url_path="conciliar")
    def conciliar(self, request, uuid=None):
        """
        Vincula una transaccion con una factura o proveedor (conciliacion bancaria manual).

        PATCH /api/v1/bancos/transacciones/{uuid}/conciliar/
        Body: { factura_uuid, proveedor_uuid, conciliado }
        """
        try:
            transaccion = self.get_object()
            serializer = TransaccionBancariaConciliarSerializer(
                transaccion, data=request.data, partial=True
            )
            serializer.is_valid(raise_exception=True)
            if conciliacion_mueve_pago_a_proveedor(transaccion, serializer.validated_data):
                denegado = respuesta_si_no_es_admin(request)
                if denegado:
                    return denegado
            transaccion = self.service_conciliar_transaccion(transaccion, serializer.validated_data)
            return Response(
                TransaccionBancariaDetailSerializer(transaccion).data, status=status.HTTP_200_OK
            )
        except Exception as e:
            return self.handle_service_error(e)

    @action(detail=True, methods=["get"], url_path="sugerencias")
    def sugerencias(self, request, uuid=None):
        """
        Fase 8-12: motor de sugerencias. Solo lectura -- nunca escribe.
        GET /api/v1/bancos/transacciones/{uuid}/sugerencias/

        PLAN_IDENTIFICACION_CLIENTE_CONSIGNACIONES_BANCOS_LOOP.md (LOOP 3): agrega
        `calificacion_cliente` (FUERTE/DEBIL/AMBIGUO/SIN_CANDIDATOS) para consignaciones
        (valor >= 0) -- clave nueva y opcional, no rompe consumidores existentes de
        `results`. PLAN_REESTRUCTURACION_CAUSACIONES_BANCOS_CONCILIACION_CXC_CXP_UI_LOOP.md
        (LOOP 6): mismo tratamiento para `calificacion_proveedor` en egresos
        (valor < 0) -- `calificar_cliente()` es generico sobre cualquier lista
        de candidatos con `score`, se reutiliza tal cual, nunca se duplica.
        """
        try:
            transaccion = self.get_object()
            candidatos = BankTransactionMatchingService.sugerir(transaccion)
            serializer = MovimientoBancarioSugerenciaSerializer(candidatos, many=True)
            calificacion_cliente = None
            calificacion_proveedor = None
            if transaccion.valor >= 0:
                candidatos_cliente = [c for c in candidatos if c["tipo"] == "CLIENTE"]
                calificacion_cliente = BankTransactionMatchingService.calificar_cliente(
                    candidatos_cliente
                )
            else:
                candidatos_proveedor = [c for c in candidatos if c["tipo"] == "PROVEEDOR"]
                calificacion_proveedor = BankTransactionMatchingService.calificar_cliente(
                    candidatos_proveedor
                )
            return Response(
                {
                    "results": serializer.data,
                    "calificacion_cliente": calificacion_cliente,
                    "calificacion_proveedor": calificacion_proveedor,
                },
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return self.handle_service_error(e)

    @action(detail=True, methods=["get", "post"], url_path="aplicaciones")
    def aplicaciones(self, request, uuid=None):
        """
        Fase 5-7: aplicaciones multiples por movimiento (split de pagos).
        GET  /api/v1/bancos/transacciones/{uuid}/aplicaciones/  -> lista
        POST /api/v1/bancos/transacciones/{uuid}/aplicaciones/  -> crea
        Editar/eliminar una aplicacion puntual: ver MovimientoBancarioAplicacionViewSet
        (/api/v1/bancos/aplicaciones/{uuid}/).
        """
        try:
            transaccion = self.get_object()

            if request.method == "GET":
                qs = MovimientoBancarioAplicacionSelector.get_list(
                    transaccion_uuid=transaccion.uuid
                )
                serializer = MovimientoBancarioAplicacionSerializer(qs, many=True)
                return Response({"results": serializer.data}, status=status.HTTP_200_OK)

            serializer = MovimientoBancarioAplicacionSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            if serializer.validated_data.get("tipo_referencia") in TIPOS_QUE_PAGAN_PROVEEDOR:
                denegado = respuesta_si_no_es_admin(request)
                if denegado:
                    return denegado
            aplicacion = self.service_crear_aplicacion(transaccion, serializer.validated_data)
            return Response(
                MovimientoBancarioAplicacionSerializer(aplicacion).data,
                status=status.HTTP_201_CREATED,
            )
        except Exception as e:
            return self.handle_service_error(e)

    @extend_schema(
        request=RegistrarPrestamoSerializer,
        responses={201: MovimientoBancarioAplicacionSerializer},
    )
    @action(detail=True, methods=["post"], url_path="registrar-prestamo")
    def registrar_prestamo(self, request, uuid=None):
        """
        El abono es un prestamo de un socio a la empresa: crea la deuda en Cuentas por pagar (tipo
        PRESTAMO_SOCIO, fecha = la del movimiento, sin plazo fijo) y aplica el movimiento a ella.
        Se deshace quitando la aplicacion (si la deuda no tiene abonos).
        """
        from apps.bancos.services.prestamo_recibido_service import PrestamoRecibidoService

        try:
            transaccion = self.get_object()
            entrada = RegistrarPrestamoSerializer(data=request.data)
            entrada.is_valid(raise_exception=True)
            aplicacion = PrestamoRecibidoService.registrar_por_uuid(
                transaccion,
                entrada.validated_data["proveedor_uuid"],
                entrada.validated_data.get("notas", ""),
            )
            return Response(
                MovimientoBancarioAplicacionSerializer(aplicacion).data,
                status=status.HTTP_201_CREATED,
            )
        except Exception as e:
            return self.handle_service_error(e)

    @action(detail=True, methods=["post"], url_path="asignar-pago")
    def asignar_pago(self, request, uuid=None):
        """
        PLAN_REESTRUCTURACION_CAUSACIONES_BANCOS_CONCILIACION_CXC_CXP_UI_LOOP.md
        (LOOP 5, §40): confirma en una sola operacion atomica la asignacion
        de este movimiento a una o varias facturas -- o se aplican todas las
        lineas, o ninguna (nunca aplicaciones parciales si una linea falla).

        POST /api/v1/bancos/transacciones/{uuid}/asignar-pago/
        Body: {"tercero": {"tipo": "CLIENTE"|"PROVEEDOR", "uuid": "..."},
               "asignaciones": [{"factura_uuid": "...", "monto": "..."}, ...]}
        """
        try:
            transaccion = self.get_object()
            serializer = AsignarPagoSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            if transaccion.valor < 0:  # una salida solo se aplica a facturas de compra / CxP
                denegado = respuesta_si_no_es_admin(request)
                if denegado:
                    return denegado

            aplicaciones = self.service_asignar_pago_multiple(
                transaccion,
                serializer.validated_data["asignaciones"],
                serializer.validated_data.get("tercero"),
            )
            return Response(
                {"results": MovimientoBancarioAplicacionSerializer(aplicaciones, many=True).data},
                status=status.HTTP_201_CREATED,
            )
        except Exception as e:
            return self.handle_service_error(e)

    @extend_schema(request=EmparejarClientesSerializer, responses={200: dict})
    @action(detail=False, methods=["post"], url_path="emparejar")
    def emparejar(self, request):
        """
        Empareja los abonos del extracto sin aplicar con los pagos de clientes (nombre, NIT, cuenta, banco,
        fecha, monto, factura y soportes del correo). modo=simular solo propone; modo=aplicar aplica lo que
        alcance `confianza_minima` (EXACTA por defecto) y deja el resto para revision.
        """
        entrada = EmparejarClientesSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        d = entrada.validated_data
        try:
            movimientos = EmparejamientoClientesService.movimientos_pendientes(
                d["desde"], d["hasta"], d["extracto"]
            )
            if d["transacciones"]:
                movimientos = movimientos.filter(uuid__in=d["transacciones"])
            propuestas = EmparejamientoClientesService.proponer(movimientos[:_MAX_EMPAREJAR])
            resumen = {}
            for p in propuestas:
                resumen[p["confianza"]] = resumen.get(p["confianza"], 0) + 1
            respuesta = {"modo": d["modo"], "resumen": resumen, "propuestas": propuestas}
            if d["modo"] == "aplicar":
                respuesta["resultado"] = EmparejamientoClientesService.aplicar(
                    propuestas, d["confianza_minima"]
                )
            return Response(respuesta, status=status.HTTP_200_OK)
        except Exception as e:
            return self.handle_service_error(e)

    @action(detail=False, methods=["get"], url_path="search-facturas")
    def search_facturas(self, request):
        """
        Busca facturas por naturaleza (VENTA | COMPRA), numero, NIT o razon social.
        GET /api/v1/bancos/transacciones/search-facturas/?q=<term>&naturaleza=VENTA|COMPRA

        - naturaleza=VENTA: facturas emitidas al cliente.
        - naturaleza=COMPRA: facturas recibidas de proveedor.
        - sin naturaleza: ambas.
        """
        from django.db.models import Q

        from apps.facturas.models import Factura

        q = request.query_params.get("q", "").strip()
        naturaleza = request.query_params.get("naturaleza", "").upper()
        page_size = _page_size(request, 15, 30)

        qs = (
            Factura.objects.filter()
            .only(
                "id",
                "uuid",
                "numero",
                "prefijo",
                "naturaleza",
                "tipo",
                "estado",
                "estado_pago",
                "receptor_nit",
                "receptor_razon_social",
                "emisor_nit",
                "emisor_razon_social",
                "total",
                "fecha_emision",
            )
            .order_by("-fecha_emision")
        )

        # Filtrar por naturaleza (VENTA | COMPRA)
        if naturaleza in ("VENTA", "COMPRA"):
            qs = qs.filter(naturaleza=naturaleza)

        # Busqueda por texto: numero, NITs y razones sociales de ambas partes.
        if q:
            qs = qs.filter(
                Q(numero__icontains=q)
                | Q(receptor_nit__icontains=q)
                | Q(receptor_razon_social__icontains=q)
                | Q(emisor_nit__icontains=q)
                | Q(emisor_razon_social__icontains=q)
            )

        results = []
        for f in qs[:page_size]:
            # Para VENTA el tercero relevante es el receptor.
            # Para COMPRA el tercero relevante es el emisor.
            if f.naturaleza == "VENTA":
                nit = f.receptor_nit
                nombre = f.receptor_razon_social
            else:
                nit = f.emisor_nit
                nombre = f.emisor_razon_social

            tipo_display = {
                "FE": "Factura Electronica",
                "NC": "Nota Credito",
                "ND": "Nota Debito",
            }.get(f.tipo, f.tipo)

            results.append(
                {
                    "uuid": str(f.uuid),
                    "numero": f.numero or "",
                    "prefijo": f.prefijo or "",
                    "naturaleza": f.naturaleza or "",
                    "tipo": f.tipo or "",
                    "tipo_display": tipo_display,
                    "estado": f.estado or "",
                    "estado_pago": f.estado_pago or "",
                    "nit": nit or "",
                    "nombre": nombre or "",
                    "total": str(f.total),
                    "fecha": f.fecha_emision.strftime("%d/%m/%Y") if f.fecha_emision else "",
                }
            )
        return Response({"results": results}, status=status.HTTP_200_OK)

    @action(detail=False, methods=["get"], url_path="search-proveedores")
    def search_proveedores(self, request):
        """
        Busca proveedores por NIT, razon_social o nombre_comercial.
        GET /api/v1/bancos/transacciones/search-proveedores/?q=<term>
        """
        from django.db.models import Q

        from apps.proveedores.models import Proveedor

        q = request.query_params.get("q", "").strip()
        page_size = _page_size(request, 10, 20)

        qs = Proveedor.objects.filter(activo=True).only(
            "id",
            "uuid",
            "tipo_documento",
            "numero_documento",
            "razon_social",
            "nombre_comercial",
            "email_contacto",
            "ciudad",
            "banco",
            "tipo_cuenta",
            "numero_cuenta",
        )

        if q:
            qs = qs.filter(
                Q(numero_documento__icontains=q)
                | Q(razon_social__icontains=q)
                | Q(nombre_comercial__icontains=q)
                | Q(ciudad__icontains=q)
            )

        results = [
            {
                "uuid": str(p.uuid),
                "tipo_documento": p.tipo_documento,
                "numero_documento": p.numero_documento,
                "razon_social": p.razon_social,
                "nombre_comercial": p.nombre_comercial or "",
                "email": p.email_contacto or "",
                "ciudad": p.ciudad or "",
                "banco": p.banco or "",
                "tipo_cuenta": p.tipo_cuenta or "",
                "numero_cuenta": p.numero_cuenta or "",
            }
            for p in qs[:page_size]
        ]
        return Response({"results": results}, status=status.HTTP_200_OK)

    @action(detail=False, methods=["get"], url_path="search-clientes")
    def search_clientes(self, request):
        """
        Busca clientes por NIT, razon_social, nombre_comercial o ciudad.
        GET /api/v1/bancos/transacciones/search-clientes/?q=<term>
        """
        from django.db.models import Q

        from apps.clientes.models import Cliente

        q = request.query_params.get("q", "").strip()
        page_size = _page_size(request, 10, 20)

        qs = Cliente.objects.filter(activo=True).only(
            "id",
            "uuid",
            "tipo_documento",
            "numero_documento",
            "razon_social",
            "nombre_comercial",
            "email",
            "ciudad",
        )
        if q:
            qs = qs.filter(
                Q(numero_documento__icontains=q)
                | Q(razon_social__icontains=q)
                | Q(nombre_comercial__icontains=q)
                | Q(ciudad__icontains=q)
            )

        results = [
            {
                "uuid": str(c.uuid),
                "tipo_documento": c.tipo_documento,
                "numero_documento": c.numero_documento,
                "razon_social": c.razon_social,
                "nombre_comercial": c.nombre_comercial or "",
                "email": c.email or "",
                "ciudad": c.ciudad or "",
            }
            for c in qs[:page_size]
        ]
        return Response({"results": results}, status=status.HTTP_200_OK)


class MovimientoBancarioAplicacionViewSet(
    MovimientoBancarioAplicacionServiceMixin,
    ServiceErrorMixin,
    BaseModelViewSet,
):
    """
    Editar/eliminar una aplicacion puntual (Fase 5-7).

    Crear/listar por transaccion: ver
    TransaccionBancariaViewSet.aplicaciones() (/transacciones/{uuid}/aplicaciones/),
    que es el flujo principal desde el detalle del extracto. Este ViewSet
    cubre GET/PATCH/DELETE directos por uuid de la aplicacion (ej. desde un
    listado propio de "todas mis aplicaciones pendientes").
    """

    queryset = MovimientoBancarioAplicacion.objects.none()
    serializer_class = MovimientoBancarioAplicacionSerializer
    http_method_names = ["get", "patch", "delete", "head", "options"]
    pagination_class = StandardResultsSetPagination
    renderer_classes = [JSONRenderer]
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ["fecha_aplicacion", "monto_aplicado", "created_at"]
    ordering = ["-fecha_aplicacion", "-created_at"]
    permission_classes = [IsOperadorOrAdminOrReadOnly]

    def get_queryset(self):
        if not hasattr(self, "action") or self.action is None:
            return MovimientoBancarioAplicacion.objects.none()
        if self.action == "list":
            return self.get_qs_list()
        return self.get_qs_detail()

    def update(self, request, *args, **kwargs):
        try:
            instance = self.get_object()
            serializer = self.get_serializer(instance, data=request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            tipos = (instance.tipo_referencia, serializer.validated_data.get("tipo_referencia"))
            if any(tipo in TIPOS_QUE_PAGAN_PROVEEDOR for tipo in tipos):
                denegado = respuesta_si_no_es_admin(request)
                if denegado:
                    return denegado
            aplicacion = self.service_editar_aplicacion(instance, serializer.validated_data)
            return Response(self.get_serializer(aplicacion).data, status=status.HTTP_200_OK)
        except Exception as e:
            return self.handle_service_error(e)

    def destroy(self, request, *args, **kwargs):
        try:
            instance = self.get_object()
            denegado = (
                respuesta_si_no_es_admin(request)
                if instance.tipo_referencia in TIPOS_QUE_PAGAN_PROVEEDOR
                else None
            ) or respuesta_si_quita_prestamo_contabilizado(request, instance)
            if denegado:
                return denegado
            self.service_eliminar_aplicacion(instance)
            return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return self.handle_service_error(e)


class SincronizacionBancariaViewSet(ServiceErrorMixin, BaseModelViewSet):
    """
    Abonos y reversas de movimientos bancarios que no se pudieron reflejar en Cartera/CxP (auditoria bancos #1).
    GET /sincronizaciones/?estado=PENDIENTE lista los pendientes (la UI muestra el aviso con su conteo);
    POST /sincronizaciones/{uuid}/reintentar/ y POST /sincronizaciones/reintentar-todas/ los reintentan.
    """

    queryset = SincronizacionBancaria.objects.all()
    serializer_class = SincronizacionBancariaSerializer
    http_method_names = ["get", "post", "head", "options"]
    pagination_class = StandardResultsSetPagination
    renderer_classes = [JSONRenderer]
    permission_classes = [IsOperadorOrAdminOrReadOnly]

    def get_queryset(self):
        qs = SincronizacionBancaria.objects.all()
        estado = self.request.query_params.get("estado")
        if estado:
            qs = qs.filter(estado=estado.upper())
        return qs

    def create(self, request, *args, **kwargs):
        raise MethodNotAllowed("POST")  # solo las crea el sistema al fallar una sincronizacion

    @action(detail=True, methods=["post"], url_path="reintentar")
    def reintentar(self, request, uuid=None):
        try:
            sincronizacion = self.get_object()
            resuelta = PaymentApplicationService.reintentar(sincronizacion)
            sincronizacion.refresh_from_db()
            return Response(
                {"resuelta": resuelta, **self.get_serializer(sincronizacion).data},
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return self.handle_service_error(e)

    @action(detail=False, methods=["post"], url_path="reintentar-todas")
    def reintentar_todas(self, request):
        try:
            pendientes = list(SincronizacionBancaria.objects.filter(estado="PENDIENTE"))
            resueltas = sum(1 for p in pendientes if PaymentApplicationService.reintentar(p))
            return Response(
                {
                    "intentadas": len(pendientes),
                    "resueltas": resueltas,
                    "pendientes": len(pendientes) - resueltas,
                },
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return self.handle_service_error(e)


class SoportePagoCorreoViewSet(ServiceErrorMixin, BaseModelViewSet):
    """
    Soportes de pago (comprobantes, desprendibles) hallados en el buzon de correo, para identificar las
    cuentas de origen y los bancos de los clientes en la conciliacion bancaria.
    GET lista (filtros estado, clase, banco, desde, hasta, search);
    POST escanear/ busca en el buzon elegido (`buzon`, obligatorio con 2+ buzones activos; acotado:
    continuar con after_uid mientras has_more, o retoma solo el cursor del buzon si no se envia);
    GET {uuid}/sugerencias/ movimientos del extracto que coinciden; POST {uuid}/vincular/ y {uuid}/estado/.
    """

    queryset = SoportePagoCorreo.objects.all()
    serializer_class = SoportePagoCorreoSerializer
    http_method_names = ["get", "post", "head", "options"]
    pagination_class = StandardResultsSetPagination
    renderer_classes = [JSONRenderer]
    permission_classes = [IsOperadorOrAdminOrReadOnly]

    def get_queryset(self):
        qs = SoportePagoCorreo.objects.select_related("cuenta_bancaria", "transaccion")
        p = self.request.query_params
        if p.get("estado"):
            qs = qs.filter(estado=p["estado"].upper())
        if p.get("clase"):
            qs = qs.filter(clase=p["clase"].upper())
        if p.get("banco"):
            qs = qs.filter(banco=p["banco"].upper())
        if p.get("desde"):
            qs = qs.filter(fecha_pago__gte=p["desde"])
        if p.get("hasta"):
            qs = qs.filter(fecha_pago__lte=p["hasta"])
        if p.get("search"):
            from django.db.models import Q

            texto = p["search"]
            qs = qs.filter(
                Q(asunto__icontains=texto)
                | Q(remitente__icontains=texto)
                | Q(beneficiario__icontains=texto)
                | Q(referencia__icontains=texto)
            )
        return qs

    @extend_schema(exclude=True)  # no hay alta manual: Swagger no debe ofrecer este POST
    def create(self, request, *args, **kwargs):
        raise MethodNotAllowed("POST")  # solo las crea la busqueda en el buzon

    @staticmethod
    def _cliente_o_404(uuid):
        from apps.clientes.models import Cliente

        cliente = Cliente.objects.filter(uuid=uuid).first()
        if cliente is None:
            raise NotFound("Cliente no encontrado.")
        return cliente

    @extend_schema(
        parameters=[
            OpenApiParameter(
                "cliente", OpenApiTypes.UUID, description="Solo los soportes de pago del cliente"
            )
        ]
    )
    def list(self, request, *args, **kwargs):
        """Con ?cliente=<uuid>: solo los soportes que respaldan pagos de ese cliente (o traen su NIT),
        cada uno con el pago del extracto y las facturas a las que se asocia."""
        cliente_uuid = request.query_params.get("cliente")
        if not cliente_uuid:
            return super().list(request, *args, **kwargs)
        consulta = AuditoriaCobrosClienteQuerySerializer(data={"cliente": cliente_uuid})
        consulta.is_valid(raise_exception=True)
        cliente = self._cliente_o_404(consulta.validated_data["cliente"])
        informe = AuditoriaCobrosService.auditar(cliente)
        mapa = AuditoriaCobrosService.asociaciones_de_soportes(informe, cliente)
        qs = self.filter_queryset(self.get_queryset()).filter(uuid__in=list(mapa))
        contexto = {
            **self.get_serializer_context(),
            "asociaciones_cliente": AuditoriaCobrosService.a_json(mapa),
        }
        page = self.paginate_queryset(qs)
        filas = page if page is not None else qs
        datos = SoportePagoCorreoSerializer(filas, many=True, context=contexto).data
        return self.get_paginated_response(datos) if page is not None else Response(datos)

    @extend_schema(parameters=[AuditoriaCobrosClienteQuerySerializer], responses={200: dict})
    @action(detail=False, methods=["get"], url_path="auditoria-cliente")
    def auditoria_cliente(self, request):
        """
        GET auditoria-cliente/?cliente=<uuid>&desde=&hasta= -- auditoria de cobros del cliente: sus
        facturas, los pagos del extracto con su soporte, a que facturas corresponde cada pago y cuanto
        desconto (con la retencion estandar que lo explicaria, si alguna cuadra). Solo lectura.
        """
        consulta = AuditoriaCobrosClienteQuerySerializer(data=request.query_params)
        consulta.is_valid(raise_exception=True)
        d = consulta.validated_data
        cliente = self._cliente_o_404(d["cliente"])
        informe = AuditoriaCobrosService.auditar(cliente, desde=d["desde"], hasta=d["hasta"])
        return Response(AuditoriaCobrosService.a_json(informe))

    @extend_schema(
        parameters=[AuditoriaCobrosClienteQuerySerializer],
        responses={
            (200, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"): (
                OpenApiTypes.BINARY
            )
        },
    )
    @action(detail=False, methods=["get"], url_path="auditoria-cliente/exportar")
    def auditoria_cliente_exportar(self, request):
        """GET auditoria-cliente/exportar/?cliente=<uuid> -- la misma auditoria en Excel."""
        from django.http import HttpResponse
        from django.utils.text import slugify

        from apps.bancos.services.auditoria_cobros_export import exportar_xlsx
        from apps.empresa.models import Empresa

        consulta = AuditoriaCobrosClienteQuerySerializer(data=request.query_params)
        consulta.is_valid(raise_exception=True)
        d = consulta.validated_data
        cliente = self._cliente_o_404(d["cliente"])
        informe = AuditoriaCobrosService.auditar(cliente, desde=d["desde"], hasta=d["hasta"])
        empresa = Empresa.objects.first()
        contenido = exportar_xlsx(informe, empresa.razon_social if empresa else "")
        nombre = (
            f"auditoria_cobros_{slugify(cliente.razon_social)[:40]}_"
            f"{informe['generado']:%Y%m%d}.xlsx"
        )
        respuesta = HttpResponse(
            contenido,
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        respuesta["Content-Disposition"] = f'attachment; filename="{nombre}"'
        return respuesta

    @extend_schema(request=ConfirmarAsociacionCobroSerializer, responses={200: dict})
    @action(detail=False, methods=["post"], url_path="auditoria-cliente/confirmar")
    def auditoria_cliente_confirmar(self, request):
        """
        POST auditoria-cliente/confirmar/ -- registra en Bancos la asociacion de un abono del extracto
        con sus facturas (MovimientoBancarioAplicacion, con sus validaciones de saldo) y el abono en
        Cartera. Es la unica accion de la auditoria que escribe.
        """
        from apps.bancos.models import TransaccionBancaria
        from apps.bancos.services.crud_service import MovimientoBancarioAplicacionCRUDService

        entrada = ConfirmarAsociacionCobroSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        d = entrada.validated_data
        cliente = self._cliente_o_404(d["cliente"])
        tx = TransaccionBancaria.objects.filter(uuid=d["transaccion_uuid"]).first()
        if tx is None:
            raise NotFound("Movimiento bancario no encontrado.")
        try:
            with transaction.atomic():
                creadas = MovimientoBancarioAplicacionCRUDService.asignar_pago_multiple(
                    tx,
                    [
                        {
                            "factura_uuid": str(a["factura_uuid"]),
                            "monto": a["monto"],
                            "origen_matching": "MANUAL",
                        }
                        for a in d["asignaciones"]
                    ],
                    {"tipo": "CLIENTE", "uuid": str(cliente.uuid)},
                )
                if d["soporte_uuid"]:
                    SoportePagoCorreo.objects.filter(uuid=d["soporte_uuid"]).update(
                        estado=SoportePagoCorreo.Estado.VINCULADO, transaccion=tx
                    )
        except Exception as e:
            return self.handle_service_error(e)
        return Response({"aplicaciones": len(creadas)}, status=status.HTTP_200_OK)

    @extend_schema(request=EscanearSoportesPagoSerializer, responses={200: dict})
    @action(detail=False, methods=["post"], url_path="escanear")
    def escanear(self, request):
        entrada = EscanearSoportesPagoSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        d = entrada.validated_data
        try:
            resumen = SoportesPagoCorreoService.buscar_en_buzon(
                d["desde"], d["hasta"], d["after_uid"], d["buzon"]
            )
            return Response(resumen, status=status.HTTP_200_OK)
        except Exception as e:
            return self.handle_service_error(e)

    @extend_schema(request=AprenderCuentasSerializer, responses={200: dict})
    @action(detail=False, methods=["post"], url_path="aprender-cuentas")
    def aprender_cuentas(self, request):
        """
        Cruza los soportes de pago con los clientes y registra las cuentas de origen que traen completas
        (numero, banco y tipo). modo=simular solo lista; lo incompleto se informa con lo que falta.
        """
        entrada = AprenderCuentasSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        try:
            propuestas = CuentasClientesService.proponer()
            respuesta = {"modo": entrada.validated_data["modo"]}
            if entrada.validated_data["modo"] == "aplicar":
                respuesta.update(CuentasClientesService.aplicar(propuestas))
            respuesta["propuestas"] = CuentasClientesService.publico(propuestas)
            return Response(respuesta, status=status.HTTP_200_OK)
        except Exception as e:
            return self.handle_service_error(e)

    @extend_schema(responses={200: TransaccionBancariaListSerializer(many=True)})
    @action(detail=True, methods=["get"], url_path="sugerencias")
    def sugerencias(self, request, uuid=None):
        soporte = self.get_object()
        movimientos = SoportesPagoCorreoService.sugerir_transacciones(soporte)
        return Response(TransaccionBancariaListSerializer(movimientos, many=True).data)

    @extend_schema(
        request=VincularSoportePagoSerializer, responses={200: SoportePagoCorreoSerializer}
    )
    @action(detail=True, methods=["post"], url_path="vincular")
    def vincular(self, request, uuid=None):
        entrada = VincularSoportePagoSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        try:
            soporte = SoportesPagoCorreoService.vincular(
                self.get_object(), entrada.validated_data["transaccion"]
            )
            return Response(self.get_serializer(soporte).data)
        except Exception as e:
            return self.handle_service_error(e)

    @extend_schema(
        request=CambiarEstadoSoportePagoSerializer, responses={200: SoportePagoCorreoSerializer}
    )
    @action(detail=True, methods=["post"], url_path="estado")
    def estado(self, request, uuid=None):
        entrada = CambiarEstadoSoportePagoSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        try:
            soporte = SoportesPagoCorreoService.cambiar_estado(
                self.get_object(), entrada.validated_data["estado"]
            )
            return Response(self.get_serializer(soporte).data)
        except Exception as e:
            return self.handle_service_error(e)
