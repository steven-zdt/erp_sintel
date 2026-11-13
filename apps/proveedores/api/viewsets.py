import logging
from types import SimpleNamespace

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import Q
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response

from apps.core.api.base import BaseModelViewSet
from apps.core.api.pagination import StandardResultsSetPagination
from apps.core.api.permissions import IsAdminOrReadOnly, IsAdminRole, IsOperadorOrAdmin
from apps.core.api.renderers import SafeTemplateHTMLRenderer
from apps.core.api.utils import render_template_safe
from apps.core.datatable import ColumnFilter, ColumnFilterType, DataTableServer, DataTableSpec

# PROVEEDORES_NIIF_CHOICES eliminado — AGENTS.md: ninguna app de negocio
# debe tener referencias contables. Contabilidad es la unica propietaria.
from apps.core.ejercicios import pagos_no_gestionados_activo
from apps.core.rut_archivos import vincular as vincular_rut
from apps.perfil.services.crud_service import PerfilCRUDService
from apps.proveedores.api.import_mixin import ProveedorImportMixin
from apps.proveedores.api.serializers import (
    BuscarSoportesPagoProveedorSerializer,
    CandidatoSoportePagoProveedorSerializer,
    ConfirmarSoportePagoProveedorSerializer,
    CuentasPagarAbonoSerializer,
    CuentasPagarDetailSerializer,
    CuentasPagarListSerializer,
    CuentasPagarPagarLoteSerializer,
    DesdeRutProveedorSerializer,
    FacturaCxPListSerializer,
    PagoProveedorSerializer,
    ProveedorDetailSerializer,
    ProveedorEntradaSerializer,
    ProveedorListSerializer,
    RegistrarPagoProveedorSerializer,
    RepresentanteDetailSerializer,
    RepresentanteListSerializer,
    RespaldarPagoSerializer,
    ReversarPagoProveedorSerializer,
    SolicitudPagoProveedorSerializer,
    SoportePagoProveedorSerializer,
)
from apps.proveedores.models import CuentasPagar, PagoProveedor, Proveedor, Representante
from apps.proveedores.services.api_mixins import (
    CuentasPagarServiceMixin,
    ProveedorServiceMixin,
    RepresentanteServiceMixin,
)
from apps.proveedores.services.business_service import ProveedorExistenteError
from apps.proveedores.services.selectors import CuentasPagarSelector, ProveedorSelector

logger = logging.getLogger(__name__)


def _cuerpo_error(exc) -> dict:
    """Cuerpo 400 legible: con str() un ValidationError salia como repr
    ("{'error': [ErrorDetail(string=...)]}")."""
    if isinstance(exc, DRFValidationError):
        return exc.detail if isinstance(exc.detail, dict) else {"error": exc.detail}
    if isinstance(exc, DjangoValidationError):
        return exc.message_dict if hasattr(exc, "error_dict") else {"error": exc.messages}
    return {"error": str(exc)}


class ProveedorViewSet(ProveedorImportMixin, ProveedorServiceMixin, BaseModelViewSet):
    """ViewSet para Proveedores v3.5 - Refactorizado a Service Layer."""

    lookup_field = "uuid"
    lookup_url_kwarg = "uuid"
    queryset = Proveedor.objects.none()
    serializer_class = ProveedorDetailSerializer
    pagination_class = StandardResultsSetPagination
    permission_classes = [IsAdminOrReadOnly]
    renderer_classes = [JSONRenderer, SafeTemplateHTMLRenderer]

    def get_serializer_class(self):
        """Selecciona el serializer según la acción."""
        if self.action == "list":
            return ProveedorListSerializer
        return ProveedorDetailSerializer

    def get_queryset(self):
        return Proveedor.objects.all()

    def list(self, request):
        """Endpoint para Tabulator (Selector Modular + CuentasPagar inline)."""
        search = request.query_params.get("search", "").strip()

        queryset = self.proveedor_selector.get_list(search if search else None)

        page = self.paginate_queryset(queryset)
        rows = page if page is not None else list(queryset)

        # CuentasPagar: una query agrupada para todos los proveedores de la pagina
        uuids = [p.uuid for p in rows if p.uuid]
        cuentas_pagar_map = self.proveedor_selector.get_cuentas_pagar_resumen(uuids)

        ctx = self.get_serializer_context()
        ctx["cuentas_pagar_map"] = cuentas_pagar_map

        serializer = ProveedorListSerializer(rows, many=True, context=ctx)
        if page is not None:
            return self.get_paginated_response(serializer.data)
        return Response(serializer.data)

    @action(detail=False, methods=["post"], url_path="dt")
    def dt(self, request):
        """
        DataTables 3.x server-side (mismo patron ya validado en Ventas/
        Bancos/Facturas/Clientes -- ver docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md).
        Reemplaza ProveedorTable/ProveedorTableView (django-tables2,
        retirados) para el directorio. La grilla de Cuentas por Pagar
        tambien migro, ver CuentasPagarViewSet.dt() mas abajo (endpoint
        MANUAL -- su fuente es una lista Python, no un QuerySet real).
        cuentas_pagar_resumen se recalcula por pagina via serializer_context
        (misma estrategia sin N+1 que ya usa list()).
        """
        base_qs = self.proveedor_selector.get_list(None, None)

        def _context(req, qs_paginated):
            uuids = [p.uuid for p in qs_paginated if p.uuid]
            ctx = self.get_serializer_context()
            ctx["cuentas_pagar_map"] = self.proveedor_selector.get_cuentas_pagar_resumen(uuids)
            return ctx

        spec = DataTableSpec(
            fields_map={
                0: "razon_social",
                1: "tipo_persona",
                2: "numero_documento",
                3: "regimen_tributario",
                5: "activo",
            },
            search_fields=[
                "razon_social",
                "numero_documento",
                "email_contacto",
                "nombre_comercial",
            ],
            base_qs=base_qs,
            serializer=ProveedorListSerializer,
            column_filters={
                0: ColumnFilter("razon_social", ColumnFilterType.ICONTAINS),
                1: ColumnFilter("tipo_persona", ColumnFilterType.EXACT),
                2: ColumnFilter("numero_documento", ColumnFilterType.ICONTAINS),
                # Columna 3 renderiza regimen_tributario + badge de
                # retenedor; el filtro real es sobre es_retenedor (mismo
                # criterio que clientes/api/viewsets.py::ClienteViewSet.dt()).
                3: ColumnFilter("es_retenedor", ColumnFilterType.EXACT),
                5: ColumnFilter("activo", ColumnFilterType.EXACT),
            },
            serializer_context=_context,
        )
        return DataTableServer(spec).handle(request)

    def get_object(self):
        """
        Resuelve el proveedor por UUID (con fallback a PK).
        """
        lookup_url_kwarg = self.lookup_url_kwarg or self.lookup_field
        lookup_value = self.kwargs.get(lookup_url_kwarg)

        if not lookup_value:
            raise NotFound("ID no proporcionado.")

        # 1. Intentar por UUID si el valor parece uno (len > 10 o contiene guiones)
        if len(str(lookup_value)) > 10 or "-" in str(lookup_value):
            obj = Proveedor.objects.filter(uuid=lookup_value).first()
            if obj:
                return obj

        # 2. Fallback a PK (si es numérico)
        if str(lookup_value).isdigit():
            obj = Proveedor.objects.filter(pk=lookup_value).first()
            if obj:
                return obj

        raise NotFound("Proveedor no encontrado.")

    def retrieve(self, request, *args, **kwargs):
        """Obtiene detalle de un proveedor."""
        proveedor = self.get_object()
        serializer = ProveedorDetailSerializer(proveedor, context=self.get_serializer_context())
        return Response(serializer.data)

    @extend_schema(request=ProveedorEntradaSerializer, responses={201: ProveedorDetailSerializer})
    def create(self, request, *args, **kwargs):
        """
        Crea un proveedor delegando al Business Service.

        `representante` (dict opcional en el body): datos del Representante
        principal a crear en la MISMA transaccion -- ver
        ProveedorBusinessService.crear_proveedor(). No es un campo del
        modelo Proveedor, se extrae de request.data antes de validar contra
        ProveedorDetailSerializer (que la ignoraria de todas formas al no
        estar declarado, pero se extrae explicito para pasarlo al service).
        """
        representante_data = request.data.get("representante") or None
        if representante_data is not None and not isinstance(representante_data, dict):
            return Response(
                {"representante": ["Debe ser un objeto con los datos del representante."]},
                status=status.HTTP_400_BAD_REQUEST,
            )
        serializer = ProveedorDetailSerializer(
            data=request.data, context=self.get_serializer_context()
        )
        if serializer.is_valid():
            # Perfil perezoso: un cliente solo-API (JWT/Swagger) puede no tenerlo aun.
            from apps.perfil.services.crud_service import PerfilCRUDService

            usuario = PerfilCRUDService.create_profile(request.user)
            proveedor = self.proveedor_service.crear_proveedor(
                serializer.validated_data,
                representante_data=representante_data,
                usuario=usuario,
            )
            return Response(
                ProveedorDetailSerializer(proveedor, context=self.get_serializer_context()).data,
                status=status.HTTP_201_CREATED,
            )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @extend_schema(
        request=DesdeRutProveedorSerializer,
        responses={201: dict, 200: dict, 409: dict, 422: dict},
    )
    @action(detail=False, methods=["post"], url_path="desde-rut")
    def desde_rut(self, request):
        """
        POST /api/v1/proveedores/desde-rut/ -- crea el proveedor con el resultado del RUT (ya revisado por el usuario).

        201 = creado; 200 = actualizado (solo con `sobrescribir`); 409 = ya existe un proveedor con ese NIT;
        422 = el RUT no pasa la validacion tributaria o falta el representante legal. Requiere rol ADMIN.
        """
        entrada = DesdeRutProveedorSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        try:
            proveedor, creado = self.proveedor_service.registrar_desde_rut(
                entrada.validated_data["datos"],
                sobrescribir=entrada.validated_data["sobrescribir"],
                ajustes=entrada.validated_data.get("ajustes"),
                representante=entrada.validated_data.get("representante"),
            )
        except ProveedorExistenteError as exc:
            return Response(
                {
                    "codigo": "proveedor_existente",
                    "mensaje": "Ya existe un proveedor con ese NIT; use sobrescribir=true para actualizarlo.",
                    "uuid": str(exc.proveedor.uuid),
                    "razon_social": exc.proveedor.razon_social,
                },
                status=status.HTTP_409_CONFLICT,
            )
        except (DRFValidationError, DjangoValidationError) as exc:
            return Response(
                {
                    "codigo": "datos_invalidos",
                    "mensaje": "El RUT no es valido",
                    "detalle": _cuerpo_error(exc),
                },
                status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            )
        vincular_rut(entrada.validated_data.get("archivo_rut_uuid"), "PROVEEDOR", proveedor.uuid)
        return Response(
            {
                "uuid": str(proveedor.uuid),
                "creado": creado,
                "numero_documento": proveedor.numero_documento,
                "digito_verificacion": proveedor.digito_verificacion,
                "razon_social": proveedor.razon_social,
                "regimen_tributario": proveedor.regimen_tributario,
                "actividad_economica_ciiu": proveedor.actividad_economica_ciiu,
                "representantes": proveedor.representantes.count(),
            },
            status=status.HTTP_201_CREATED if creado else status.HTTP_200_OK,
        )

    def update(self, request, *args, **kwargs):
        """Actualiza un proveedor delegando al Business Service."""
        proveedor = self.get_object()
        serializer = ProveedorDetailSerializer(
            proveedor, data=request.data, partial=False, context=self.get_serializer_context()
        )
        if serializer.is_valid():
            proveedor = self.proveedor_service.actualizar_proveedor(
                proveedor, serializer.validated_data
            )
            return Response(
                ProveedorDetailSerializer(proveedor, context=self.get_serializer_context()).data
            )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    def partial_update(self, request, *args, **kwargs):
        """Actualización parcial delegando al Business Service."""
        proveedor = self.get_object()
        serializer = ProveedorDetailSerializer(
            proveedor, data=request.data, partial=True, context=self.get_serializer_context()
        )
        if serializer.is_valid():
            proveedor = self.proveedor_service.actualizar_proveedor(
                proveedor, serializer.validated_data
            )
            return Response(
                ProveedorDetailSerializer(proveedor, context=self.get_serializer_context()).data
            )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    def destroy(self, request, *args, **kwargs):
        """Eliminación delegando lógica de protección al Business Service."""
        proveedor = self.get_object()
        try:
            self.proveedor_service.eliminar_proveedor(proveedor)
            return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/crear",
    )
    def render_offcanvas_crear(self, request):
        """Renderiza offcanvas de creación (FSD Compliant)."""
        return self.get_offcanvas_response(request, template_suffix="crear")

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-kpis",
    )
    def render_kpis(self, request):
        """Tarjetas de la lista (HTMX): cuanto se debe, activos, retenedores e inactivos."""
        context = {
            "kpis": ProveedorSelector.get_kpis(),
            "por_pagar": CuentasPagarSelector.resumen_por_empresa(),
        }
        return render_template_safe(
            context, "proveedores/partials/kpis_proveedores.html", request=request
        )

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/importar",
    )
    def render_offcanvas_importar(self, request):
        """Renderiza el wizard de importación masiva (Excel/CSV) -- no
        necesita contexto de DB, el wizard corre via AJAX propio
        (proveedor_import.js)."""
        return Response({}, template_name="proveedores/offcanvas_importar_proveedores.html")

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/editar",
    )
    def render_offcanvas_editar(self, request):
        """Renderiza offcanvas de edición (FSD Compliant)."""
        return self.get_offcanvas_response(request, template_suffix="editar")

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/detalle",
    )
    def render_offcanvas_detalle(self, request):
        """Renderiza offcanvas en modo detalle (FSD Compliant)."""
        return self.get_offcanvas_response(request, template_suffix="detalle")

    def get_offcanvas_response(self, request, template_suffix="crear"):
        """Helper para renderizar el Offcanvas con el contexto NIIF."""
        proveedor = None
        id_instancia = request.query_params.get("id")

        if id_instancia:
            # v3.5.2: Priorizamos UUID para lookup seguro
            proveedor = self.proveedor_selector.get_by_uuid(id_instancia)
            if not proveedor and str(id_instancia).isdigit():
                # Fallback por PK para compatibilidad
                proveedor = self.proveedor_selector.get_by_id(id_instancia)

        # Datos reales del usuario actual -- solo para precargar el
        # Representante principal cuando tipo_persona=NATURAL (ver
        # ProveedorBusinessService.crear_proveedor()/_construir_payload_
        # representante()). numero_documento/tipo_documento NUNCA se
        # precargan aqui: ni User ni Perfil los tienen.
        perfil = getattr(request.user, "perfil", None)
        usuario_actual = None
        if perfil is not None and not proveedor:
            nombre = f"{getattr(request.user, 'first_name', '') or ''} {getattr(request.user, 'last_name', '') or ''}".strip()
            usuario_actual = {
                "nombre_completo": nombre or getattr(request.user, "email", "") or "",
                "email_contacto": getattr(request.user, "email", "") or "",
                "telefono_contacto": getattr(perfil, "telefono_corporativo", "") or "",
                "cargo": getattr(perfil, "cargo", "") or "Representante Legal",
            }

        context = {
            "proveedor": proveedor,
            "usuario_actual": usuario_actual,
            "tipo_persona_choices": Proveedor.TIPO_PERSONA,
            "tipo_documento_choices": Proveedor.TIPO_DOCUMENTO,
            "regimen_choices": Proveedor.REGIMEN,
            "tipo_cuenta_choices": [("AHORROS", "Ahorros"), ("CORRIENTE", "Corriente")],
            "modo_detalle": template_suffix == "detalle",
        }

        # v3.5.2: Template universal unificado para evitar desincronización de IDs
        template_name = "proveedores/offcanvas_form.html"
        return render_template_safe(context, template_name, request=request)

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="gestor-offcanvas",
    )
    def gestor_offcanvas(self, request):
        """Alias para retrocompatibilidad."""
        return self.get_offcanvas_response(request, template_suffix="crear")


# (CuentaPorPagarViewSet unificado en CuentasPagarViewSet)


# ==============================================================================
# CuentasPagar ViewSet
# ==============================================================================


class CuentasPagarViewSet(CuentasPagarServiceMixin, BaseModelViewSet):
    """
    ViewSet para el sub-modulo de Cuentas por Pagar (Control de Deudas a Proveedores).

    Endpoints:
      GET  /api/v1/proveedores/cuentas-pagar/                -> list
      GET  /api/v1/proveedores/cuentas-pagar/{uuid}/         -> retrieve
      POST /api/v1/proveedores/cuentas-pagar/                -> create (registrar_cuenta_pagar)
      POST /api/v1/proveedores/cuentas-pagar/{uuid}/registrar-abono/ -> registrar_abono
      GET  /api/v1/proveedores/cuentas-pagar/dashboard-kpis/ -> dashboard_kpis
    """

    queryset = CuentasPagar.objects.none()
    permission_classes = [IsAdminOrReadOnly]
    pagination_class = StandardResultsSetPagination

    def get_serializer_class(self):
        if self.action == "list":
            return CuentasPagarListSerializer
        return CuentasPagarDetailSerializer

    def get_object(self):
        # queryset es none(): sin esto PATCH/PUT (UpdateModelMixin) respondian 404 siempre.
        obj = self.cuentas_pagar_selector.get_by_uuid(uuid_val=self.kwargs.get("uuid"))
        if obj is None:
            raise NotFound("Registro de Cuentas por Pagar no encontrado.")
        self.check_object_permissions(self.request, obj)
        return obj

    def list(self, request, *args, **kwargs):
        """
        Lista Cuentas por Pagar: Facturas de compra + CxP sin
        Factura asociada (generadas al aprobar una Orden de Compra o creadas
        a mano) — ver CuentasPagarSelector.qs_list_unificado() (hallazgo real
        2026-08-26: esta vista antes ignoraba por completo el modelo
        CuentasPagar salvo para abonos).

        Filtros opcionales:
          ?proveedor_uuid=<uuid>  — filtrar por proveedor
          ?estado_pago=SIN_PAGO|PARCIAL  (las PAGADA nunca se listan)
          ?vencidas=true          — solo obligaciones vencidas no pagadas
          ?search=<texto>         — numero de factura/CxP, razon social o NIT del proveedor
        """
        proveedor_uuid = request.query_params.get("proveedor_uuid") or request.query_params.get(
            "proveedor_id"
        )
        estado_pago = request.query_params.get("estado_pago")
        vencidas = request.query_params.get("vencidas", "").lower() == "true"
        search = (request.query_params.get("search") or "").strip() or None

        qs = self.cuentas_pagar_selector.qs_list_unificado(
            proveedor_uuid=proveedor_uuid,
            estado_pago=estado_pago,
            vencidas=vencidas,
            search=search,
        )
        page = self.paginate_queryset(qs)
        rows = page if page is not None else list(qs)
        serializer = FacturaCxPListSerializer(rows, many=True)
        if page is not None:
            return self.get_paginated_response(serializer.data)
        return Response(serializer.data)

    @action(detail=False, methods=["post"], url_path="dt")
    def dt(self, request):
        """
        DataTables 3.x server-side, pero MANUAL (no via
        apps/core/datatable.py::DataTableServer/DataTableSpec, que asume
        un QuerySet real de un solo modelo) -- qs_list_unificado() mezcla 2
        origenes (Factura(COMPRA) + CuentasPagar manuales/generadas desde
        Compras) en una lista Python ya materializada, ver su propio
        docstring: "No es un QuerySet real". Reemplaza CuentasPagarTable/
        CuentasPagarTableView (django-tables2, retirados). Reutiliza
        qs_list_unificado() (misma SSoT y filtros server-side ya validados
        por list()) para busqueda/estado_pago/vencidas -- orden y paginado
        se aplican en Python sobre la lista ya filtrada, DataTables solo
        ve el contrato {draw, recordsTotal, recordsFiltered, data}.

        estado_pago/vencidas llegan por query string en la URL del ajax
        (igual que ?naturaleza= en FacturaViewSet.dt()), no por el body de
        DataTables -- son chips de filtro top-level, no un filtro por
        columna.
        """
        body = request.data if hasattr(request, "data") else {}

        def _entero(clave, por_defecto):
            try:
                return int(body.get(clave, por_defecto) or por_defecto)
            except TypeError, ValueError:
                return por_defecto

        draw = _entero("draw", 0)
        start = max(_entero("start", 0), 0)
        length = _entero("length", 10)
        busqueda = body.get("search")
        search_value = (
            str(busqueda.get("value") or "").strip() or None if isinstance(busqueda, dict) else None
        )
        estado_pago = (request.query_params.get("estado_pago") or "").strip() or None
        vencidas = request.query_params.get("vencidas", "").lower() == "true"

        records_total = len(self.cuentas_pagar_selector.qs_list_unificado())

        filas = self.cuentas_pagar_selector.qs_list_unificado(
            estado_pago=estado_pago,
            vencidas=vencidas,
            search=search_value,
        )
        records_filtered = len(filas)

        # Indices de las columnas de cuentas_pagar_list.js (3 = "Le debes" no se ordena).
        ORDER_FIELDS = {
            0: "numero",
            1: "emisor_razon_social",
            2: "fecha_emision",
            3: "total",
            5: "payment_due_date",
            6: "estado_pago",
        }
        order = body.get("order")
        if not isinstance(order, list) or not order or not isinstance(order[0], dict):
            order = []
        if order and filas:
            columna = order[0].get("column")
            field = ORDER_FIELDS.get(columna) if isinstance(columna, int) else None
            if field:
                filas = sorted(
                    filas,
                    key=lambda f: (getattr(f, field) is None, getattr(f, field)),
                    reverse=(order[0].get("dir") == "desc"),
                )

        page = filas[start : start + length] if length > 0 else filas
        serializer = FacturaCxPListSerializer(page, many=True)
        return Response(
            {
                "draw": draw,
                "recordsTotal": records_total,
                "recordsFiltered": records_filtered,
                "data": serializer.data,
            }
        )

    def retrieve(self, request, *args, **kwargs):
        """
        Detalle ("Ver") de una fila de Cuentas por Pagar -- acepta los 2
        origenes del listado unificado (ver CuentasPagarSelector.
        qs_list_unificado): una CuentasPagar real (usa el ModelSerializer
        completo), o una Factura(COMPRA) que aun no tiene CuentasPagar
        vinculada (solo lectura, sin materializar -- ver
        CuentasPagarSelector.resolver_fila_por_uuid, GET nunca escribe).
        """
        uuid_val = self.kwargs.get("uuid")
        cuenta_pagar_obj = self.cuentas_pagar_selector.get_by_uuid(uuid_val=uuid_val)
        if cuenta_pagar_obj:
            return Response(CuentasPagarDetailSerializer(cuenta_pagar_obj).data)

        fila = self.cuentas_pagar_selector.resolver_fila_por_uuid(uuid_val=uuid_val)
        if not fila:
            raise NotFound("Registro de Cuentas por Pagar no encontrado.")
        return Response(FacturaCxPListSerializer(fila).data)

    def create(self, request, *args, **kwargs):
        """
        Registra una nueva obligacion en las Cuentas por Pagar.
        DSV: valida que el proveedor exista.
        """
        proveedor_uuid = request.data.get("proveedor_uuid")

        if not proveedor_uuid:
            return Response(
                {"error": "El proveedor_uuid es obligatorio."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # DSV: resolver proveedor
        proveedor = (
            Proveedor.objects.filter(uuid=proveedor_uuid).only("id", "uuid", "activo").first()
        )

        if not proveedor:
            raise NotFound("Proveedor no encontrado.")

        # Validacion con el serializer
        serializer = CuentasPagarDetailSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        serializer.validated_data.pop("proveedor_uuid", None)

        try:
            # Delegamos la creacion al Service Layer
            cuenta_pagar_obj = self.cuentas_pagar_service.registrar_cuenta_pagar(
                proveedor=proveedor,
                datos_cuenta_pagar=serializer.validated_data,
            )
            return Response(
                CuentasPagarDetailSerializer(cuenta_pagar_obj).data,
                status=status.HTTP_201_CREATED,
            )
        except Exception as exc:
            return Response(_cuerpo_error(exc), status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=["post"], url_path="registrar-abono")
    def registrar_abono(self, request, *args, **kwargs):
        """
        Registra un abono parcial o total sobre una factura en las Cuentas por Pagar.
        """
        uuid_val = self.kwargs.get("uuid")
        serializer = CuentasPagarAbonoSerializer(data=request.data)

        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        try:
            cuenta_pagar_obj = self.cuentas_pagar_service.registrar_abono(
                cuenta_pagar_uuid=uuid_val,
                monto=serializer.validated_data["monto"],
                observaciones=serializer.validated_data.get("observaciones", ""),
            )
            return Response(CuentasPagarDetailSerializer(cuenta_pagar_obj).data)
        except Exception as exc:
            return Response(_cuerpo_error(exc), status=status.HTTP_400_BAD_REQUEST)

    @extend_schema(
        request=RegistrarPagoProveedorSerializer,
        responses={201: PagoProveedorSerializer(many=True), 202: SolicitudPagoProveedorSerializer},
    )
    @action(
        detail=False,
        methods=["post"],
        url_path="registrar-pago",
        permission_classes=[IsOperadorOrAdmin],
    )
    def registrar_pago(self, request):
        """
        POST /api/v1/proveedores/cuentas-pagar/registrar-pago/ -- registra un pago. Puede cubrir varias
        facturas del mismo proveedor; no admite excedente. D-P2: lo que registra un ADMIN se aplica
        (201); lo que registra un OPERADOR queda pendiente en el Centro de Aprobaciones (202) y no
        mueve saldos ni asientos hasta que otro ADMIN lo apruebe.
        """
        from apps.proveedores.services.solicitud_pago_service import SolicitudPagoProveedorService

        serializer = RegistrarPagoProveedorSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        datos = serializer.validated_data
        resultado, pagos, _evidencia = SolicitudPagoProveedorService.registrar(
            usuario=request.user,
            perfil=PerfilCRUDService.perfil_de(request.user),
            datos={
                "aplicaciones": [
                    {"cuenta_pagar_uuid": a["cuenta_pagar_uuid"], "valor": a["valor"]}
                    for a in datos["aplicaciones"]
                ],
                "fecha": datos.get("fecha"),
                "medio": datos.get("medio", ""),
                "referencia": datos.get("referencia", ""),
                "observaciones": datos.get("observaciones", ""),
                "valor_total_pago": datos.get("valor_total_pago"),
                "transaccion_uuid": datos.get("transaccion_uuid"),
            },
        )
        if resultado == "PENDIENTE":
            return Response(
                SolicitudPagoProveedorSerializer(pagos).data, status=status.HTTP_202_ACCEPTED
            )
        pagos = PagoProveedor.objects.filter(pk__in=[p.pk for p in pagos]).select_related(
            "cuenta_pagar", "registrado_por__user", "confirmado_por__user"
        )
        return Response(
            PagoProveedorSerializer(pagos, many=True).data, status=status.HTTP_201_CREATED
        )

    @extend_schema(
        request=ReversarPagoProveedorSerializer, responses={200: PagoProveedorSerializer}
    )
    @action(
        detail=False,
        methods=["post"],
        url_path="reversar-pago",
        permission_classes=[IsAdminRole],
    )
    def reversar_pago(self, request):
        """
        POST /api/v1/proveedores/cuentas-pagar/reversar-pago/ -- solo ADMIN. Libera la factura
        (saldo y estado se restauran); el pago queda REVERSADO y se conserva el rastro.
        """
        from apps.proveedores.services.pagos_proveedor_service import PagoProveedorService

        serializer = ReversarPagoProveedorSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        reverso = PagoProveedorService.reversar_pago(
            pago_uuid=serializer.validated_data["pago_uuid"],
            motivo=serializer.validated_data["motivo"],
            perfil=PerfilCRUDService.perfil_de(request.user),
        )
        return Response(PagoProveedorSerializer(reverso).data)

    @extend_schema(request=RespaldarPagoSerializer, responses={200: PagoProveedorSerializer})
    @action(
        detail=False,
        methods=["post"],
        url_path="respaldar-pago",
        permission_classes=[IsAdminRole],
    )
    def respaldar_pago(self, request):
        """
        POST .../cuentas-pagar/respaldar-pago/ -- solo ADMIN. Vincula un pago historico (cargado en lote, sin
        debito bancario) con el debito del extracto del mismo valor: deja de estar marcado «sin respaldo».
        """
        from apps.proveedores.services.pagos_proveedor_service import PagoProveedorService

        serializer = RespaldarPagoSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        pago = PagoProveedorService.respaldar_pago(
            pago_uuid=serializer.validated_data["pago_uuid"],
            transaccion_uuid=serializer.validated_data["transaccion_uuid"],
            motivo=serializer.validated_data["motivo"],
            perfil=PerfilCRUDService.perfil_de(request.user),
        )
        return Response(PagoProveedorSerializer(pago).data)

    @extend_schema(responses={200: dict})
    @action(detail=False, methods=["get"], url_path="pagos-sin-respaldo")
    def pagos_sin_respaldo(self, request):
        """
        GET .../cuentas-pagar/pagos-sin-respaldo/ -- pagos historicos sin debito bancario que los respalde,
        con los debitos candidatos (mismo valor, sin aplicar). Es un informe: no cambia nada.
        """
        from apps.proveedores.services.pagos_proveedor_service import PagoProveedorService

        filas, total = [], 0
        for p in PagoProveedorService.pagos_sin_respaldo():
            total += p.monto
            filas.append(
                {
                    "pago_uuid": str(p.uuid),
                    "factura": p.cuenta_pagar.numero_factura,
                    "proveedor": p.cuenta_pagar.proveedor.razon_social,
                    "fecha": p.fecha.isoformat(),
                    "monto": f"{p.monto:.2f}",
                    "origen": p.origen,
                    "debitos_candidatos": [
                        {
                            "transaccion_uuid": str(t.uuid),
                            "fecha": t.fecha.isoformat(),
                            "descripcion": t.descripcion,
                        }
                        for t in PagoProveedorService.debitos_candidatos(p)
                    ],
                }
            )
        return Response({"cantidad": len(filas), "total": f"{total:.2f}", "pagos": filas})

    # -- Comprobantes de pago saliente hallados en el correo (Entrega 4; solo ADMIN/OPERADOR) --------
    @extend_schema(responses={200: CandidatoSoportePagoProveedorSerializer(many=True)})
    @action(
        detail=True,
        methods=["get"],
        url_path="soportes-candidatos",
        permission_classes=[IsOperadorOrAdmin],
    )
    def soportes_candidatos(self, request, uuid=None):
        """
        GET .../{uuid}/soportes-candidatos/ -- comprobantes de pago saliente ya indexados por Bancos que podrian
        ser el pago de esta factura de compra (uuid de la CxP o de la Factura). Son candidatos: no cambian nada.
        """
        from apps.proveedores.services.cxp_mail_service import CxpMailService

        candidatos = CxpMailService.candidatos(uuid)
        return Response(CandidatoSoportePagoProveedorSerializer(candidatos, many=True).data)

    @extend_schema(request=BuscarSoportesPagoProveedorSerializer, responses={200: dict})
    @action(
        detail=True,
        methods=["post"],
        url_path="buscar-soportes",
        permission_classes=[IsOperadorOrAdmin],
    )
    def buscar_soportes(self, request, uuid=None):
        """
        POST .../{uuid}/buscar-soportes/ -- pide a Bancos/Maildigester revisar el buzon (solo lectura) y
        devuelve el resumen con los candidatos de esta factura.
        """
        from apps.proveedores.services.cxp_mail_service import CxpMailService

        entrada = BuscarSoportesPagoProveedorSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        datos = entrada.validated_data
        try:
            resumen = CxpMailService.buscar(
                uuid, datos.get("desde"), datos.get("hasta"), datos.get("buzon")
            )
        except DRFValidationError:
            raise
        except Exception:
            logger.exception("cxp: no se pudo consultar el buzon")
            return Response(
                {"detail": "No se pudo consultar el buzon de correo. Intente de nuevo."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        resumen["candidatos"] = CandidatoSoportePagoProveedorSerializer(
            resumen["candidatos"], many=True
        ).data
        return Response(resumen)

    @extend_schema(
        request=ConfirmarSoportePagoProveedorSerializer,
        responses={201: SoportePagoProveedorSerializer, 202: SolicitudPagoProveedorSerializer},
    )
    @action(
        detail=False,
        methods=["post"],
        url_path="confirmar-soporte",
        permission_classes=[IsOperadorOrAdmin],
    )
    def confirmar_soporte(self, request):
        """
        POST .../confirmar-soporte/ -- confirmacion humana de un comprobante del correo: registra el pago (una
        o varias facturas del mismo proveedor, origen CORREO, «sin respaldo bancario» hasta vincular su debito)
        y congela la evidencia. Sin fecha en el comprobante se usa la de recepcion del correo.
        """
        from apps.proveedores.services.cxp_mail_service import CxpMailService

        entrada = ConfirmarSoportePagoProveedorSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        datos = entrada.validated_data
        from apps.proveedores.services.solicitud_pago_service import SolicitudPagoProveedorService

        resultado, solicitud, evidencia = SolicitudPagoProveedorService.registrar(
            usuario=request.user,
            perfil=PerfilCRUDService.perfil_de(request.user),
            datos={
                "soporte_uuid": datos["soporte_uuid"],
                "aplicaciones": [
                    {"cuenta_pagar_uuid": a["cuenta_pagar_uuid"], "valor": a["valor"]}
                    for a in datos["aplicaciones"]
                ],
                "fecha": datos.get("fecha"),
                "medio": datos.get("medio", ""),
                "referencia": datos.get("referencia", ""),
                "observaciones": datos.get("observaciones", ""),
            },
        )
        if resultado == "PENDIENTE":
            return Response(
                SolicitudPagoProveedorSerializer(solicitud).data, status=status.HTTP_202_ACCEPTED
            )
        # Fuera de la transaccion del pago: si el buzon no responde, el pago ya es valido.
        evidencia = CxpMailService.archivar_adjunto(evidencia)
        return Response(
            SoportePagoProveedorSerializer(evidencia).data, status=status.HTTP_201_CREATED
        )

    @extend_schema(request=None, responses={200: SolicitudPagoProveedorSerializer})
    @action(
        detail=False,
        methods=["post"],
        url_path=r"solicitudes-pago/(?P<solicitud_uuid>[0-9a-fA-F-]{36})/cancelar",
        permission_classes=[IsOperadorOrAdmin],
    )
    def cancelar_solicitud_pago(self, request, solicitud_uuid=None):
        """POST .../solicitudes-pago/{uuid}/cancelar/ -- quien registro el pago (o un ADMIN) retira su solicitud."""
        from apps.proveedores.services.solicitud_pago_service import SolicitudPagoProveedorService

        solicitud = SolicitudPagoProveedorService.cancelar(
            solicitud_uuid=solicitud_uuid,
            usuario=request.user,
            perfil=PerfilCRUDService.perfil_de(request.user),
        )
        return Response(SolicitudPagoProveedorSerializer(solicitud).data)

    @extend_schema(responses={(200, "application/pdf"): bytes})
    @action(
        detail=False,
        methods=["get"],
        url_path=r"soportes-pago/(?P<grupo>[0-9a-fA-F-]{36})/pdf",
        permission_classes=[IsOperadorOrAdmin],
    )
    def soporte_pdf(self, request, grupo=None):
        """GET .../soportes-pago/{grupo}/pdf/ -- PDF del soporte de pago (datos extraidos vs confirmados)."""
        from django.http import HttpResponse

        from apps.proveedores.services.cxp_mail_service import CxpMailService

        contenido = CxpMailService.pdf_soporte(grupo)
        logger.info("cxp: descarga de soporte PDF grupo=%s usuario=%s", grupo, request.user.pk)
        respuesta = HttpResponse(contenido, content_type="application/pdf")
        respuesta["Content-Disposition"] = f'inline; filename="soporte-pago-{grupo}.pdf"'
        return respuesta

    @extend_schema(responses={(200, "application/octet-stream"): bytes})
    @action(
        detail=False,
        methods=["get"],
        url_path=r"soportes-pago/(?P<grupo>[0-9a-fA-F-]{36})/adjunto",
        permission_classes=[IsOperadorOrAdmin],
    )
    def soporte_adjunto(self, request, grupo=None):
        """GET .../soportes-pago/{grupo}/adjunto/ -- el adjunto original guardado del correo."""
        from django.http import FileResponse

        from apps.proveedores.models import SoportePagoProveedor

        evidencia = SoportePagoProveedor.objects.filter(grupo=grupo).first()
        if (
            evidencia is None
            or evidencia.adjunto_estado != "GUARDADO"
            or not evidencia.adjunto_original
        ):
            raise NotFound("Este pago no tiene un adjunto guardado.")
        logger.info("cxp: descarga de adjunto grupo=%s usuario=%s", grupo, request.user.pk)
        return FileResponse(
            evidencia.adjunto_original.open("rb"),
            as_attachment=True,
            filename=evidencia.nombre_adjunto or "soporte-pago.pdf",
        )

    @extend_schema(responses={200: PagoProveedorSerializer(many=True)})
    @action(detail=True, methods=["get"], url_path="historial-pagos")
    def historial_pagos(self, request, uuid=None):
        """
        GET /api/v1/proveedores/cuentas-pagar/{uuid}/historial-pagos/ -- pagos, aplicaciones y
        reversos de una factura. `uuid` puede ser el de la CxP o el de la Factura de compra.
        """
        pagos = (
            PagoProveedor.objects.filter(
                Q(cuenta_pagar__uuid=uuid) | Q(cuenta_pagar__factura_uuid=uuid)
            )
            .select_related(
                "cuenta_pagar", "reversa_de", "registrado_por__user", "confirmado_por__user"
            )
            .order_by("-fecha", "-id")
        )
        return Response(PagoProveedorSerializer(pagos, many=True).data)

    @extend_schema(
        parameters=[
            OpenApiParameter("proveedor_uuid", str, required=True),
            OpenApiParameter("corte", str, description="Facturas emitidas hasta AAAA-MM-DD."),
            OpenApiParameter("incluir_pagadas", bool),
        ],
        responses={(200, "application/pdf"): bytes},
    )
    @action(detail=False, methods=["get"], url_path="estado-cuenta")
    def estado_cuenta(self, request):
        """
        GET .../cuentas-pagar/estado-cuenta/?proveedor_uuid=&corte=&incluir_pagadas= -- PDF con las
        facturas de UN proveedor, armado con el mismo selector de la lista (mismas cifras).
        """
        import uuid as uuid_lib
        from datetime import date

        from django.http import HttpResponse

        from apps.proveedores.services.estado_cuenta_service import EstadoCuentaProveedorService

        try:
            proveedor_uuid = uuid_lib.UUID(
                (request.query_params.get("proveedor_uuid") or "").strip()
            )
        except ValueError:
            raise DRFValidationError(
                {"proveedor_uuid": ["Indique el proveedor (uuid valido)."]}
            ) from None
        proveedor = Proveedor.objects.filter(uuid=proveedor_uuid).first()
        if proveedor is None:
            raise NotFound("Proveedor no encontrado.")
        corte = None
        crudo = (request.query_params.get("corte") or "").strip()
        if crudo:
            try:
                corte = date.fromisoformat(crudo)
            except ValueError:
                raise DRFValidationError({"corte": ["Fecha invalida (AAAA-MM-DD)."]}) from None
        incluir_pagadas = request.query_params.get("incluir_pagadas") in ("1", "true", "True")
        contenido = EstadoCuentaProveedorService.pdf(
            proveedor=proveedor, corte=corte, incluir_pagadas=incluir_pagadas
        )
        respuesta = HttpResponse(contenido, content_type="application/pdf")
        respuesta["Content-Disposition"] = f'inline; filename="estado-cuenta-{proveedor.uuid}.pdf"'
        return respuesta

    @extend_schema(request=CuentasPagarPagarLoteSerializer, responses={200: dict})
    @action(detail=False, methods=["post"], url_path="pagar-lote")
    def pagar_lote(self, request, *args, **kwargs):
        """
        Pago rapido: salda por completo las obligaciones con saldo (todas, las de un proveedor o
        las `uuids` indicadas). `modo=simular` solo informa cuantas y cuanto; `modo=aplicar` paga.
        """
        serializer = CuentasPagarPagarLoteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        datos = serializer.validated_data
        try:
            resultado = self.cuentas_pagar_service.pagar_lote(
                uuids=datos.get("uuids"),
                aplicar=datos["modo"] == "aplicar",
                observaciones=datos.get("observaciones", ""),
                proveedor_uuid=datos.get("proveedor_uuid"),
                fecha=datos.get("fecha"),
                contabilizar=datos["contabilizar"],
            )
        except Exception as exc:
            return Response(_cuerpo_error(exc), status=status.HTTP_400_BAD_REQUEST)
        return Response(resultado)

    def destroy(self, request, *args, **kwargs):
        """
        Elimina una Cuenta por Pagar (solo registros SIN Factura asociada y
        sin pagos -- ver CuentasPagarBusinessService.eliminar_cuenta_pagar).
        """
        uuid_val = self.kwargs.get("uuid")
        try:
            self.cuentas_pagar_service.eliminar_cuenta_pagar(
                cuenta_pagar_uuid=uuid_val,
            )
            return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as exc:
            return Response(_cuerpo_error(exc), status=status.HTTP_400_BAD_REQUEST)

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas",
    )
    def render_offcanvas(self, request):
        """
        Renderiza offcanvas de gestion de Cuentas por Pagar (HTMX FSD Compliant).

        `?modo=ver` fuerza el panel de solo lectura aunque la obligacion no
        este PAGADA todavia (accion "Ver" de la columna Acciones); sin ese
        parametro (accion "Abonar") se muestra el formulario si aplica.

        [RELEASE-CLOSE / PROVEEDORES-02] Antes usaba directamente el modelo
        CuentasPagar como contexto -- `cuentas_pagar.proveedor_nombre` no
        existe en ese modelo (es `proveedor.razon_social`), asi que el
        nombre del proveedor salia siempre vacio en este panel. Ademas fallaba
        con 404/vacio para filas originadas en una Factura sin CuentasPagar
        aun. Fix: resolver_fila_por_uuid() ya normaliza ambos origenes a la
        misma forma, GET nunca escribe (no materializa).
        """
        uuid_val = request.query_params.get("uuid")
        modo = (request.query_params.get("modo") or "").strip().lower()
        cuentas_pagar_ctx = None

        if uuid_val:
            fila = self.cuentas_pagar_selector.resolver_fila_por_uuid(uuid_val=uuid_val)
            if fila:
                mapa_a_cxp = {
                    "NO_PAGADA": "SIN_PAGO",
                    "PAGO_PARCIAL": "PARCIAL",
                    "PAGADA": "PAGADA",
                }
                cuentas_pagar_ctx = SimpleNamespace(
                    uuid=fila.uuid,
                    proveedor_nombre=fila.emisor_razon_social,
                    numero_factura=fila.numero,
                    fecha_vencimiento=fila.payment_due_date,
                    valor_total=fila.total,
                    saldo=fila.saldo,
                    estado_pago=mapa_a_cxp.get(fila.estado_pago, "SIN_PAGO"),
                    anulada=getattr(fila, "anulada", False),
                    # Para el enlace al estado de cuenta; sin NIT que coincida exacto no se enlaza
                    # (no se adivina el proveedor).
                    proveedor_uuid=Proveedor.objects.filter(numero_documento=fila.emisor_nit)
                    .values_list("uuid", flat=True)
                    .first(),
                )

        context = {
            "cuentas_pagar": cuentas_pagar_ctx,
            "modo": modo,
        }
        return render_template_safe(
            context,
            "proveedores/offcanvas_cuentas_pagar.html",
            request=request,
        )

    @action(
        detail=False,
        methods=["get"],
        url_path="dashboard-kpis",
        permission_classes=[IsAdminOrReadOnly],
    )
    def dashboard_kpis(self, request, *args, **kwargs):
        """
        FASE 1 — KPIs globales de Cuentas por Pagar para el Dashboard Admin.

        GET /api/v1/proveedores/cuentas-pagar/dashboard-kpis/

        Retorna:
          deuda_total_pendiente    — deuda activa total (SIN_PAGO + PARCIAL)
          total_pagado_historico   — acumulado de pagos realizados
          facturas_pendientes_count — facturas sin pagar o parciales
          facturas_pagadas_count    — facturas completamente pagadas
          deuda_vencida            — deuda con fecha_vencimiento < hoy
          facturas_vencidas_count  — facturas vencidas no pagadas
        """
        kpis = self.cuentas_pagar_selector.resumen_por_empresa()
        # Serializar Decimal → str para JSON (DRF no serializa Decimal automáticamente)
        data = {k: str(v) if hasattr(v, "as_tuple") else v for k, v in kpis.items()}
        data["pagos_no_gestionados"] = pagos_no_gestionados_activo()
        return Response(data)


# ==============================================================================
# REPRESENTANTE VIEWSET — v3.17.0 (nueva entidad)
# ==============================================================================


class RepresentanteViewSet(RepresentanteServiceMixin, BaseModelViewSet):
    """
    ViewSet para Representantes de Proveedores (v3.17.0).
    Router plano: GET /api/v1/proveedores/representantes/?proveedor_uuid=<uuid>
    """

    lookup_field = "uuid"
    lookup_url_kwarg = "uuid"
    queryset = Representante.objects.none()
    serializer_class = RepresentanteDetailSerializer
    pagination_class = StandardResultsSetPagination
    permission_classes = [IsAdminOrReadOnly]
    renderer_classes = [JSONRenderer, SafeTemplateHTMLRenderer]

    def get_serializer_class(self):
        if self.action == "list":
            return RepresentanteListSerializer
        return RepresentanteDetailSerializer

    def get_queryset(self):
        return Representante.objects.all()

    @action(detail=False, methods=["post"], url_path="dt")
    def dt(self, request):
        """
        DataTables 3.x server-side (mismo patron ya validado en Ventas/
        Bancos/Facturas/Clientes/Proveedores/Compras/Gastos/Empleados -- ver
        docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md). Reemplaza el
        Tabulator client-side de representantes_directory.html (traia TODOS
        los representantes en un solo GET sin paginacion
        server-side). Solo cubre el directorio global (sin ?proveedor_uuid) --
        el listado de representantes de UN proveedor especifico (dentro del
        offcanvas de detalle) sigue usando list() tal cual, no es una grilla
        independiente.
        """
        base_qs = self.representante_selector.get_list_por_empresa()

        spec = DataTableSpec(
            fields_map={0: "numero_documento", 1: "nombre_completo", 2: "cargo"},
            search_fields=["nombre_completo", "numero_documento", "email_contacto"],
            base_qs=base_qs,
            serializer=RepresentanteListSerializer,
            column_filters={
                0: ColumnFilter("numero_documento", ColumnFilterType.ICONTAINS),
                1: ColumnFilter("nombre_completo", ColumnFilterType.ICONTAINS),
                2: ColumnFilter("cargo", ColumnFilterType.ICONTAINS),
            },
        )
        return DataTableServer(spec).handle(request)

    def get_object(self):
        """Resuelve el representante por uuid propio (router plano, no anidado)."""
        representante_uuid = self.kwargs.get("uuid")

        obj = Representante.objects.filter(uuid=representante_uuid).first()

        if not obj:
            raise NotFound("Representante no encontrado.")
        return obj

    def list(self, request, *args, **kwargs):
        """
        Lista representantes.
        ?proveedor_uuid=<uuid>  — filtra por proveedor (desde offcanvas detalle)
        Sin param               — retorna todos (directorio global)
        """
        proveedor_uuid = request.query_params.get("proveedor_uuid")

        if proveedor_uuid:
            representantes_qs = self.representante_selector.get_list_por_proveedor(
                proveedor_uuid=proveedor_uuid
            )
        else:
            representantes_qs = self.representante_selector.get_list_por_empresa()

        page = self.paginate_queryset(representantes_qs)
        rows = page if page is not None else list(representantes_qs)

        serializer = RepresentanteListSerializer(
            rows, many=True, context=self.get_serializer_context()
        )
        if page is not None:
            return self.get_paginated_response(serializer.data)
        return Response(serializer.data)

    def create(self, request, *args, **kwargs):
        """Crea un representante. proveedor_uuid viene en el body POST."""
        proveedor_uuid = request.data.get("proveedor_uuid")

        if not proveedor_uuid:
            return Response(
                {"error": "El campo proveedor_uuid es obligatorio."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.validated_data.pop("proveedor_uuid", None)

        try:
            representante = self.representante_service.crear_representante(
                proveedor_uuid=proveedor_uuid, data=serializer.validated_data
            )
            output_serializer = RepresentanteDetailSerializer(
                representante, context=self.get_serializer_context()
            )
            return Response(output_serializer.data, status=status.HTTP_201_CREATED)
        except Exception as exc:
            logger.exception(f"Error creando representante: {exc}")
            return Response(_cuerpo_error(exc), status=status.HTTP_400_BAD_REQUEST)

    def update(self, request, *args, **kwargs):
        """Actualiza un representante (DSV via get_object)."""
        representante_uuid = self.kwargs.get("uuid")

        serializer = self.get_serializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.validated_data.pop("proveedor_uuid", None)  # el padre no cambia

        try:
            representante = self.representante_service.actualizar_representante(
                representante_uuid=representante_uuid,
                data=serializer.validated_data,
            )
            output_serializer = RepresentanteDetailSerializer(
                representante, context=self.get_serializer_context()
            )
            return Response(output_serializer.data, status=status.HTTP_200_OK)
        except Exception as exc:
            logger.exception(f"Error actualizando representante: {exc}")
            return Response(_cuerpo_error(exc), status=status.HTTP_400_BAD_REQUEST)

    def destroy(self, request, *args, **kwargs):
        """Elimina un representante (con guard representante principal)."""
        representante_uuid = self.kwargs.get("uuid")

        try:
            self.representante_service.eliminar_representante(representante_uuid=representante_uuid)
            return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as exc:
            logger.exception(f"Error eliminando representante: {exc}")
            return Response(_cuerpo_error(exc), status=status.HTTP_400_BAD_REQUEST)
