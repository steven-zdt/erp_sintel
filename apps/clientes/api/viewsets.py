"""
ViewSet para Clientes - Tabulator Implementation + HTMX Offcanvas
"""

import json
import logging

from django.db.models import Prefetch, Q
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import filters, serializers, status
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response

from apps.clientes.api.serializers import (
    BuscarSoportesSerializer,
    CandidatoSoporteSerializer,
    CarteraAbonoSerializer,
    CarteraDetailSerializer,
    CarteraListSerializer,
    ClienteDetailSerializer,
    ClienteListSerializer,
    ConfirmarSoporteSerializer,
    ContactoClienteSerializer,
    DesdeRutSerializer,
    FacturaCxCListSerializer,
    PagoClienteSerializer,
    RegistrarPagoSerializer,
    ReversarPagoSerializer,
    SoportePagoCarteraSerializer,
)
from apps.clientes.models import Cartera, Cliente, ContactoCliente, PagoCliente
from apps.clientes.services.api_mixins import (
    CarteraServiceMixin,
    ClienteServiceMixin,
    ContactoClienteServiceMixin,
)
from apps.clientes.services.business_service import ClienteExistenteError
from apps.clientes.services.selectors import (
    CarteraSelector,
)
from apps.core.api.base import BaseModelViewSet
from apps.core.api.pagination import StandardResultsSetPagination
from apps.core.api.permissions import IsAdminOrReadOnly, IsAdminRole, IsOperadorOrAdmin
from apps.core.api.renderers import SafeTemplateHTMLRenderer
from apps.core.api.utils import render_template_safe
from apps.core.datatable import ColumnFilter, ColumnFilterType, DataTableServer, DataTableSpec
from apps.core.ejercicios import pagos_no_gestionados_activo
from apps.core.rut_archivos import vincular as vincular_rut
from apps.perfil.services.crud_service import PerfilCRUDService

logger = logging.getLogger(__name__)


class ClienteViewSet(
    ClienteServiceMixin,
    ContactoClienteServiceMixin,
    CarteraServiceMixin,
    BaseModelViewSet,
):
    """
    ViewSet para Clientes con soporte Tabulator y HTMX Offcanvas.

    Endpoints:
    - GET /api/v1/clientes/ - Lista paginada (Tabulator)
    - GET /api/v1/clientes/{uuid}/ - Detalle
    - POST /api/v1/clientes/ - Crear
    - PUT /api/v1/clientes/{uuid}/ - Actualizar completo
    - PATCH /api/v1/clientes/{uuid}/ - Actualizar parcial
    - DELETE /api/v1/clientes/{uuid}/ - Eliminar
    - GET /api/v1/clientes/offcanvas/ - Renderizar HTML del Offcanvas (HTMX)
    """

    lookup_field = "uuid"
    lookup_url_kwarg = "uuid"
    queryset = Cliente.objects.none()
    serializer_class = ClienteDetailSerializer
    pagination_class = StandardResultsSetPagination
    permission_classes = [IsAdminOrReadOnly]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ["activo"]
    search_fields = ["razon_social", "numero_documento", "email"]
    ordering_fields = ["razon_social", "created_at"]

    def get_object(self):
        """Resuelve el Cliente por UUID (404 si no existe)."""
        uuid_val = self.kwargs.get(self.lookup_url_kwarg)
        obj = Cliente.objects.filter(uuid=uuid_val).first()
        if not obj:
            raise NotFound(f"Cliente con UUID {uuid_val} no encontrado.")
        return obj

    def get_queryset(self):
        contactos_qs = ContactoCliente.objects.filter(is_principal=True).only(
            "id", "cliente_id", "nombre_completo", "email"
        )
        prefetch = Prefetch("contactos", queryset=contactos_qs, to_attr="contactos_prefetched")

        return Cliente.objects.only(
            "id",
            "tipo_persona",
            "tipo_documento",
            "numero_documento",
            "razon_social",
            "nombre_comercial",
            "regimen_tributario",
            "email",
            "telefono",
            "direccion",
            "ciudad",
            "activo",
            "observaciones",
        ).prefetch_related(prefetch)

    def list(self, request):
        """
        Endpoint para Tabulator (GET /api/v1/clientes/).
        Soporta filtros servidor: tipo_persona, es_retenedor, activo, search.
        """
        search = request.query_params.get("search", "").strip() or None

        filters = {}
        tipo_persona = request.query_params.get("tipo_persona", "").strip()
        if tipo_persona:
            filters["tipo_persona"] = tipo_persona

        es_retenedor_raw = request.query_params.get("es_retenedor", "").strip().lower()
        if es_retenedor_raw in ("true", "1"):
            filters["es_retenedor"] = True

        activo_raw = request.query_params.get("activo", "").strip().lower()
        if activo_raw == "true":
            filters["activo"] = True
        elif activo_raw == "false":
            filters["activo"] = False

        queryset = self.cliente_selector.get_cliente_list(search, filters or None)

        paginator = self.pagination_class()
        page = paginator.paginate_queryset(queryset, request)
        rows = page if page is not None else list(queryset)

        serializer = ClienteListSerializer(rows, many=True, context=self.get_serializer_context())
        if page is not None:
            return paginator.get_paginated_response(serializer.data)
        return Response(serializer.data)

    @action(detail=False, methods=["post"], url_path="dt")
    def dt(self, request):
        """
        DataTables 3.x server-side (mismo patron ya validado en Ventas/
        Bancos/Facturas -- ver docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md).
        Reemplaza ClienteTable/ClienteTableView (django-tables2, retirados).
        La cartera (lo que el cliente debe) no va en esta grilla: se ve solo en la pestana Cartera.
        """
        base_qs = self.cliente_selector.get_cliente_list(None, None)

        def _context(req, qs_paginated):
            return self.get_serializer_context()

        spec = DataTableSpec(
            fields_map={0: "razon_social", 1: "tipo_persona", 4: "activo"},
            search_fields=["razon_social", "nombre_comercial", "numero_documento", "email"],
            base_qs=base_qs,
            serializer=ClienteListSerializer,
            column_filters={
                0: ColumnFilter("razon_social", ColumnFilterType.ICONTAINS),
                1: ColumnFilter("tipo_persona", ColumnFilterType.EXACT),
                # Columna 2 renderiza regimen_tributario + badge de retenedor,
                # pero el filtro real es sobre es_retenedor (mismo criterio
                # que los botones rapidos "Retenedores" ya tenian) -- no hay
                # 1:1 entre lo que se ve y el campo ORM filtrable aqui.
                2: ColumnFilter("es_retenedor", ColumnFilterType.EXACT),
                4: ColumnFilter("activo", ColumnFilterType.EXACT),
            },
            serializer_context=_context,
        )
        return DataTableServer(spec).handle(request)

    @extend_schema(
        request=DesdeRutSerializer,
        responses={201: dict, 200: dict, 409: dict, 422: dict},
    )
    @action(detail=False, methods=["post"], url_path="desde-rut")
    def desde_rut(self, request):
        """
        POST /api/v1/clientes/desde-rut/ -- crea el cliente con el resultado del RUT (ya revisado por el usuario).

        201 = creado; 200 = actualizado (solo con `sobrescribir`); 409 = ya existe un cliente con ese NIT;
        422 = el RUT no pasa la validacion tributaria (DV, CIIU, correo...). Requiere rol ADMIN (como crear clientes).
        """
        entrada = DesdeRutSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        try:
            cliente, creado = self.cliente_service.registrar_desde_rut(
                entrada.validated_data["datos"],
                sobrescribir=entrada.validated_data["sobrescribir"],
                ajustes=entrada.validated_data.get("ajustes"),
                crear_representante=entrada.validated_data["crear_representante"],
                contactos=entrada.validated_data.get("contactos"),
                cuentas_bancarias=entrada.validated_data.get("cuentas_bancarias"),
            )
        except ClienteExistenteError as exc:
            return Response(
                {
                    "codigo": "cliente_existente",
                    "mensaje": "Ya existe un cliente con ese NIT; use sobrescribir=true para actualizarlo.",
                    "uuid": str(exc.cliente.uuid),
                    "razon_social": exc.cliente.razon_social,
                },
                status=status.HTTP_409_CONFLICT,
            )
        except (
            ValidationError
        ) as exc:  # RUT que no pasa la validacion tributaria / ajustes invalidos
            return Response(
                {
                    "codigo": "datos_invalidos",
                    "mensaje": "El RUT no es valido",
                    "detalle": exc.detail,
                },
                status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            )
        vincular_rut(entrada.validated_data.get("archivo_rut_uuid"), "CLIENTE", cliente.uuid)
        return Response(
            {
                "uuid": str(cliente.uuid),
                "creado": creado,
                "numero_documento": cliente.numero_documento,
                "razon_social": cliente.razon_social,
                "regimen_tributario": cliente.regimen_tributario,
                "ciiu_principal": cliente.ciiu_principal,
                "contactos": cliente.contactos.count(),
            },
            status=status.HTTP_201_CREATED if creado else status.HTTP_200_OK,
        )

    @action(detail=False, methods=["get"], url_path="kpis")
    def kpis(self, request):
        """GET /api/v1/clientes/kpis/ — Agregados para los KPI cards (una sola query)."""
        data = self.cliente_selector.get_kpis()
        return Response(data)

    # _sync_contactos removed. Logic moved to business_service.py

    def create(self, request, *args, **kwargs):
        serializer = ClienteDetailSerializer(
            data=request.data, context=self.get_serializer_context()
        )
        if serializer.is_valid():
            contactos_raw = request.data.get("contactos")
            try:
                cliente, created = self.cliente_service.registrar_cliente_completo(
                    data=serializer.validated_data,
                    contactos_raw=contactos_raw,
                    cuentas_raw=request.data.get("cuentas_bancarias"),
                    validar_representante=True,
                )
                data = ClienteDetailSerializer(cliente, context=self.get_serializer_context()).data
                data["redirect"] = "/workspace/#clientes"
                status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
                return Response(data, status=status_code)
            except serializers.ValidationError as e:
                return Response(e.detail, status=status.HTTP_400_BAD_REQUEST)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    def update(self, request, *args, **kwargs):
        cliente = self.get_object()  # DSV applied here
        serializer = ClienteDetailSerializer(
            cliente, data=request.data, partial=False, context=self.get_serializer_context()
        )
        if serializer.is_valid():
            try:
                contactos_raw = request.data.get("contactos")
                cliente, created = self.cliente_service.registrar_cliente_completo(
                    data=serializer.validated_data,
                    contactos_raw=contactos_raw,
                    cuentas_raw=request.data.get("cuentas_bancarias"),
                    cliente_instance=cliente,
                    validar_representante=True,
                )
            except serializers.ValidationError as e:
                return Response(e.detail, status=status.HTTP_400_BAD_REQUEST)
            data = ClienteDetailSerializer(cliente, context=self.get_serializer_context()).data
            data["redirect"] = "/workspace/#clientes"
            return Response(data)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    def partial_update(self, request, *args, **kwargs):
        cliente = self.get_object()  # DSV
        serializer = ClienteDetailSerializer(
            cliente, data=request.data, partial=True, context=self.get_serializer_context()
        )

        if serializer.is_valid():
            try:
                contactos_raw = request.data.get("contactos")
                cliente, created = self.cliente_service.registrar_cliente_completo(
                    data=serializer.validated_data,
                    contactos_raw=contactos_raw,
                    cuentas_raw=request.data.get("cuentas_bancarias"),
                    cliente_instance=cliente,
                    validar_representante=True,
                )
            except serializers.ValidationError as e:
                return Response(e.detail, status=status.HTTP_400_BAD_REQUEST)
            data = ClienteDetailSerializer(cliente, context=self.get_serializer_context()).data
            data["redirect"] = "/workspace/#clientes"
            return Response(data)

        logger.error(f"[ClienteViewSet.partial_update] Errores de validación: {serializer.errors}")
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    def destroy(self, request, *args, **kwargs):
        """
        [Zero Trust] DSV via get_object and delegation to CRUD service.
        """
        cliente = self.get_object()
        try:
            self.cliente_crud.delete_cliente(cliente)
            return Response(status=status.HTTP_204_NO_CONTENT)
        except serializers.ValidationError as exc:
            return Response(exc.detail, status=status.HTTP_400_BAD_REQUEST)

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer, JSONRenderer],
        url_path="offcanvas",
    )
    def offcanvas(self, request):
        """
        Devuelve el HTML del Offcanvas para crear o editar un cliente (via HTMX).

        Renderizado robusto con render_template_safe() para manejar:
        - Template no encontrado
        - Errores de filesystem (OSError, PermissionError)

        Query params:
        - id: ID del cliente para edicion (opcional)

        Returns:
            Template HTML renderizado con contexto del cliente (si existe) y sus contactos
            O JSON con error amigable si falla
        """
        context = {"cliente": None, "contactos": [], "modo": "crear"}
        template_name = "clientes/offcanvas_crear_cliente.html"

        cliente_id = request.query_params.get("id")

        if cliente_id:
            try:
                cliente = self.get_object()
                context["cliente"] = cliente
                context["modo"] = "editar"

                contactos = self.contacto_selector.get_contacto_list(cliente_id=cliente.id)
                context["contactos"] = contactos
                context["contacto_comercial"] = next(
                    (c for c in contactos if c.es_contacto_comercial and c.activo), None
                )
                context["cuentas"] = list(cliente.cuentas_bancarias.filter(activo=True))
                template_name = "clientes/offcanvas_editar_cliente.html"
            except Cliente.DoesNotExist, NotFound:
                logger.warning(f"[offcanvas] Cliente {cliente_id} no encontrado o IDOR")
                return Response(
                    {"error": "cliente_not_found", "detail": f"Cliente {cliente_id} no existe"},
                    status=status.HTTP_404_NOT_FOUND,
                )

        context["is_draft"] = context["modo"] == "crear"

        return render_template_safe(context, template_name, request=request)

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer, JSONRenderer],
        url_path="render-offcanvas/crear",
    )
    def render_offcanvas_crear(self, request):
        """
        Endpoint HTMX RESTful para cargar offcanvas de creacion de clientes.

        Renderizado robusto con render_template_safe()

        GET /api/v1/clientes/render-offcanvas/crear/

        Returns:
            Template HTML: clientes/offcanvas_crear_cliente.html
            O JSON con error si template no se encuentra o hay error de lectura
        """
        context = {
            "cliente": None,
            "contactos": [],
            "is_draft": True,
            "modo": "crear",
        }

        return render_template_safe(
            context, "clientes/offcanvas_crear_cliente.html", request=request
        )

    @action(
        detail=True,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer, JSONRenderer],
        url_path="render-offcanvas/editar",
    )
    def render_offcanvas_editar(self, request, uuid=None):
        """
        Endpoint HTMX RESTful para cargar offcanvas de edicion de clientes.

        Renderizado robusto con render_template_safe()

        GET /api/v1/clientes/{uuid}/render-offcanvas/editar/

        Returns:
            Template HTML: clientes/offcanvas_editar_cliente.html
            O JSON con error si template no se encuentra o hay error de lectura
        """
        cliente = self.get_object()
        # PERFORMANCE BIBLE: Cargar contactos con .only()
        contactos = self.contacto_selector.get_contacto_list(cliente_id=cliente.id)

        context = {
            "cliente": cliente,
            "contactos": contactos,
            "cuentas": list(cliente.cuentas_bancarias.filter(activo=True)),
            "is_draft": False,
            "modo": "editar",
        }
        return render_template_safe(
            context,
            "clientes/offcanvas_editar_cliente.html",
            request=request,
        )

    @action(
        detail=True,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/detalle",
    )
    def render_offcanvas_detalle(self, request, uuid=None):
        """
        Endpoint HTMX RESTful para cargar offcanvas de detalle de clientes (read-only).

        GET /api/v1/clientes/{uuid}/render-offcanvas/detalle/

        Returns:
            Template HTML: clientes/offcanvas_detalle_cliente.html
        """
        cliente = self.get_object()

        # PERFORMANCE BIBLE: Cargar contactos con .only()
        contactos = self.contacto_selector.get_contacto_list(cliente_id=cliente.id)

        context = {
            "cliente": cliente,
            "contactos": contactos,
            "cuentas": list(cliente.cuentas_bancarias.filter(activo=True)),
            "modo": "detalle",
        }

        return render_template_safe(
            context, "clientes/offcanvas_detalle_cliente.html", request=request
        )


class ContactoClienteViewSet(ContactoClienteServiceMixin, BaseModelViewSet):
    """ViewSet para Contactos de Cliente."""

    lookup_field = "uuid"
    lookup_url_kwarg = "uuid"
    queryset = ContactoCliente.objects.none()
    serializer_class = ContactoClienteSerializer
    permission_classes = [IsAdminOrReadOnly]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["nombre_completo", "email", "telefono", "cargo", "cliente__razon_social"]

    def get_object(self):
        """Resuelve el contacto por UUID (404 si no existe)."""
        uuid_val = self.kwargs.get(self.lookup_url_kwarg)
        obj = ContactoCliente.objects.filter(uuid=uuid_val).first()
        if not obj:
            raise NotFound("Contacto no encontrado.")
        return obj

    http_method_names = ["get", "post", "patch", "delete"]

    def list(self, request, *args, **kwargs):
        """
        Lista paginada de contactos.
        """
        queryset = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            return self.get_paginated_response(serializer.data)

        serializer = self.get_serializer(queryset, many=True)
        return Response(serializer.data)

    def get_queryset(self):
        queryset = self.contacto_selector.get_contacto_list()

        cliente_id = self.request.query_params.get("cliente")
        if cliente_id:
            try:
                queryset = queryset.filter(cliente_id=int(cliente_id))
            except ValueError:
                queryset = queryset.none()

        return queryset

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data, context=self.get_serializer_context())
        serializer.is_valid(raise_exception=True)
        contacto = self.contacto_crud.create_contacto(serializer.validated_data)
        output = self.get_serializer(contacto, context=self.get_serializer_context())
        return Response(output.data, status=status.HTTP_201_CREATED)

    def partial_update(self, request, *args, **kwargs):
        contacto = self.get_object()  # DSV
        serializer = self.get_serializer(
            contacto, data=request.data, partial=True, context=self.get_serializer_context()
        )
        serializer.is_valid(raise_exception=True)
        try:
            contacto = self.contacto_crud.update_contacto(contacto, serializer.validated_data)
        except ValidationError as e:
            return Response(e.detail, status=status.HTTP_400_BAD_REQUEST)
        output = self.get_serializer(contacto, context=self.get_serializer_context())
        return Response(output.data, status=status.HTTP_200_OK)

    def destroy(self, request, *args, **kwargs):
        """DSV + Delegate deletion."""
        contacto = self.get_object()
        try:
            self.contacto_crud.delete_contacto(contacto)
        except ValidationError as e:
            return Response(e.detail, status=status.HTTP_400_BAD_REQUEST)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="gestor-offcanvas",
    )
    def gestor_offcanvas(self, request):
        """
        Devuelve el HTML del gestor de contactos (via HTMX).
        """
        cliente = None
        contactos = []

        cliente_id = request.query_params.get("cliente_id")
        if cliente_id:
            try:
                cliente = (
                    Cliente.objects.filter(id=int(cliente_id)).only("id", "razon_social").first()
                )
            except TypeError, ValueError:
                cliente = None
            if not cliente:
                return Response(
                    {"error": "cliente_not_found", "detail": "Cliente no encontrado"},
                    status=status.HTTP_404_NOT_FOUND,
                )
            contactos = self.contacto_selector.get_contacto_list(cliente_id=cliente.id)
        else:
            cliente = Cliente(id=None, razon_social="Seleccionar Cliente")

        context = {"cliente": cliente, "contactos": contactos}

        return render_template_safe(context, "clientes/contactos_offcanvas.html", request=request)

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer, JSONRenderer],
        url_path="render-offcanvas/crear",
    )
    def render_offcanvas_crear(self, request):
        """
        Endpoint HTMX RESTful para cargar offcanvas de creación de contacto.
        GET /api/v1/clientes/contactos/render-offcanvas/crear/

        Parámetro opcional:
        - cliente_id: Pre-rellenar cliente (ocultar selector de cliente)
        """
        cliente_id = request.query_params.get("cliente_id")
        context = {}

        if cliente_id:
            try:
                cliente = (
                    Cliente.objects.filter(id=int(cliente_id)).only("id", "razon_social").first()
                )
                if cliente:
                    context["cliente"] = cliente
            except ValueError, TypeError:
                pass

        return render_template_safe(
            context, "contactos/offcanvas_crear_contacto_cliente.html", request=request
        )

    @action(
        detail=True,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer, JSONRenderer],
        url_path="render-offcanvas/editar",
    )
    def render_offcanvas_editar(self, request, uuid=None):
        """
        Endpoint HTMX RESTful para cargar offcanvas de edición de contacto.
        GET /api/v1/clientes/contactos/{uuid}/render-offcanvas/editar/
        """
        try:
            contacto = self.get_object()
        except ContactoCliente.DoesNotExist:
            return Response(
                {"error": "contacto_not_found", "detail": f"Contacto {uuid} no existe"},
                status=status.HTTP_404_NOT_FOUND,
            )

        context = {"contacto": contacto}

        return render_template_safe(
            context, "contactos/offcanvas_editar_contacto_cliente.html", request=request
        )

    @action(
        detail=True,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer, JSONRenderer],
        url_path="render-offcanvas/detalle",
    )
    def render_offcanvas_detalle(self, request, uuid=None):
        """
        Endpoint HTMX RESTful para cargar offcanvas de detalle (read-only).
        GET /api/v1/clientes/contactos/{uuid}/render-offcanvas/detalle/
        """
        try:
            contacto = self.get_object()
        except Exception:
            raise NotFound("Contacto no encontrado") from None

        context = {"contacto": contacto}

        return render_template_safe(
            context, "contactos/offcanvas_detalle_contacto_cliente.html", request=request
        )


class CarteraViewSet(CarteraServiceMixin, BaseModelViewSet):
    """ViewSet for accounts receivable (Cartera) management."""

    lookup_field = "uuid"
    lookup_url_kwarg = "uuid"
    queryset = Cartera.objects.none()
    serializer_class = CarteraListSerializer
    pagination_class = StandardResultsSetPagination
    permission_classes = [IsAdminOrReadOnly]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["numero_factura", "cliente__razon_social"]
    ordering_fields = ["fecha_vencimiento", "created_at"]

    def get_object(self):
        """Resuelve la obligacion por UUID (404 si no existe)."""
        uuid_val = self.kwargs.get(self.lookup_url_kwarg)
        obj = Cartera.objects.filter(uuid=uuid_val).select_related("cliente").first()
        if not obj:
            raise NotFound("Obligacion de cartera no encontrada.")
        return obj

    def get_queryset(self):
        return Cartera.objects.select_related("cliente").only(
            "id",
            "uuid",
            "cliente__id",
            "cliente__uuid",
            "cliente__razon_social",
            "cliente__numero_documento",
            "numero_factura",
            "factura_uuid",
            "fecha_emision",
            "fecha_vencimiento",
            "valor_total",
            "valor_pagado",
            "estado_pago",
            "observaciones",
        )

    @staticmethod
    def _fecha_param(request, nombre):
        """Fecha AAAA-MM-DD de un query param; 400 si viene mal formada."""
        import datetime as dt

        valor = (request.query_params.get(nombre) or "").strip()
        if not valor:
            return None
        try:
            return dt.date.fromisoformat(valor)
        except ValueError:
            raise ValidationError({nombre: ["Fecha invalida; use AAAA-MM-DD."]}) from None

    def list(self, request, *args, **kwargs):
        """
        GET /api/v1/clientes/cartera/ — Lista facturas de VENTA (fuente de verdad).
        Patron Pull Model: lee de Factura.naturaleza='VENTA' (AGENTS.md §18).
        """
        cliente_uuid = request.query_params.get("cliente_uuid") or request.query_params.get(
            "cliente_id"
        )
        estado_pago = request.query_params.get("estado_pago")
        search = request.query_params.get("search", "").strip() or None
        solo_vencidas = request.query_params.get("vencidas") in ("1", "true", "True")
        solo_pendientes = request.query_params.get("pendientes") in ("1", "true", "True")

        qs = CarteraSelector.qs_list_facturas_venta(
            cliente_uuid=cliente_uuid,
            estado_pago=estado_pago,
            search=search,
            solo_vencidas=solo_vencidas,
            solo_pendientes=solo_pendientes,
            vence_desde=self._fecha_param(request, "vence_desde"),
            vence_hasta=self._fecha_param(request, "vence_hasta"),
            ordering=request.query_params.get("ordering") or None,
        )

        paginator = self.pagination_class()
        page = paginator.paginate_queryset(qs, request)
        rows = page if page is not None else list(qs)

        cartera_map = CarteraSelector.get_cartera_map_by_factura_uuids(
            factura_uuids=[r.uuid for r in rows],
        )
        serializer = FacturaCxCListSerializer(rows, many=True, context={"cartera_map": cartera_map})
        if page is not None:
            return paginator.get_paginated_response(serializer.data)
        return Response(serializer.data)

    @action(detail=False, methods=["get"], url_path="kpis")
    def kpis(self, request):
        """GET /api/v1/clientes/cartera/kpis/ — KPIs sobre Facturas VENTA."""
        data = CarteraSelector.get_cartera_kpis_facturas_venta()
        data["pagos_no_gestionados"] = pagos_no_gestionados_activo()
        return Response(data)

    @extend_schema(
        parameters=[
            OpenApiParameter(
                "corte",
                str,
                description="AAAA-MM-DD; por defecto hoy, acotado al ejercicio de trabajo.",
            )
        ],
        responses={200: dict},
    )
    @action(detail=False, methods=["get"], url_path="edades")
    def edades(self, request):
        """
        GET .../cartera/edades/?corte= -- Cartera por edades: saldo de cada cliente por dias de atraso a esa fecha.
        """
        from django.utils import timezone

        from apps.clientes.services import cartera_edades_service
        from apps.core.ejercicios import fecha_referencia

        corte = self._fecha_param(request, "corte") or fecha_referencia()
        if corte > timezone.localdate():
            raise ValidationError({"corte": ["La fecha de corte no puede ser futura."]})
        # Importes como texto exacto: un float perderia centavos.
        resultado = cartera_edades_service.edades(corte)
        return Response(json.loads(json.dumps(resultado, default=str)))

    @extend_schema(
        parameters=[
            OpenApiParameter("cliente_uuid", str, required=True),
            OpenApiParameter(
                "corte", str, description="AAAA-MM-DD: facturas emitidas hasta esa fecha."
            ),
            OpenApiParameter("incluir_pagadas", bool),
        ],
        responses={(200, "application/pdf"): bytes},
    )
    @action(detail=False, methods=["get"], url_path="estado-cuenta")
    def estado_cuenta(self, request):
        """
        GET .../cartera/estado-cuenta/?cliente_uuid=&corte=&incluir_pagadas= -- PDF con las facturas
        de UN cliente, armado con el mismo selector y serializer de la lista (mismas cifras).
        """
        import uuid as uuid_lib

        from django.http import HttpResponse

        from apps.clientes.services.estado_cuenta_service import EstadoCuentaService

        crudo = (request.query_params.get("cliente_uuid") or "").strip()
        try:
            cliente_uuid = uuid_lib.UUID(crudo)
        except ValueError:
            raise ValidationError({"cliente_uuid": ["Indique el cliente (uuid valido)."]}) from None
        cliente = Cliente.objects.filter(uuid=cliente_uuid).first()
        if cliente is None:
            raise NotFound("Cliente no encontrado.")
        corte = self._fecha_param(request, "corte")
        incluir_pagadas = request.query_params.get("incluir_pagadas") in ("1", "true", "True")

        qs = CarteraSelector.qs_list_facturas_venta(
            cliente_uuid=cliente_uuid,
            solo_pendientes=not incluir_pagadas,
            emitidas_hasta=corte,
        )
        rows = list(qs)
        cartera_map = CarteraSelector.get_cartera_map_by_factura_uuids(
            factura_uuids=[r.uuid for r in rows]
        )
        filas = FacturaCxCListSerializer(rows, many=True, context={"cartera_map": cartera_map}).data
        contenido = EstadoCuentaService.pdf(
            cliente=cliente, filas=list(filas), corte=corte, incluir_pagadas=incluir_pagadas
        )
        logger.info("cartera: estado de cuenta cliente=%s usuario=%s", cliente.pk, request.user.pk)
        respuesta = HttpResponse(contenido, content_type="application/pdf")
        respuesta["Content-Disposition"] = f'inline; filename="estado-cuenta-{cliente.uuid}.pdf"'
        return respuesta

    @extend_schema(responses={200: dict})
    @action(detail=False, methods=["get"], url_path="posibles-duplicados")
    def posibles_duplicados(self, request):
        """GET /api/v1/clientes/cartera/posibles-duplicados/ — facturas de Cartera que parecen la misma."""
        return Response(CarteraSelector.posibles_duplicados())

    @action(detail=True, methods=["post"], url_path="registrar-abono")
    def registrar_abono(self, request, uuid=None):
        """
        POST /api/v1/clientes/cartera/{uuid}/registrar-abono/
        """
        cartera = self.get_object()
        serializer = CarteraAbonoSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        monto = serializer.validated_data["monto"]
        try:
            cartera, abono_aplicado = self.cartera_service.registrar_abono(
                cartera_uuid=cartera.uuid, monto=monto
            )
            return Response(
                {
                    "detail": f"Abono de {abono_aplicado} registrado exitosamente.",
                    "saldo": str(cartera.saldo),
                    "estado_pago": cartera.estado_pago,
                    "valor_pagado": str(cartera.valor_pagado),
                },
                status=status.HTTP_200_OK,
            )
        except ValidationError as e:
            return Response(e.detail, status=status.HTTP_400_BAD_REQUEST)

    @extend_schema(
        request=RegistrarPagoSerializer, responses={201: PagoClienteSerializer(many=True)}
    )
    @action(
        detail=False,
        methods=["post"],
        url_path="registrar-pago",
        permission_classes=[IsOperadorOrAdmin],
    )
    def registrar_pago(self, request):
        """
        POST /api/v1/clientes/cartera/registrar-pago/ -- registro manual de un pago (ADMIN y
        OPERADOR). Puede cubrir varias facturas del mismo cliente; un valor mayor al saldo (o al que le
        faltan solo centavos) abona el saldo y cierra la factura.
        """
        from apps.clientes.services.pagos_cartera_service import PagoCarteraService

        serializer = RegistrarPagoSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        datos = serializer.validated_data
        pagos = PagoCarteraService.registrar_pago(
            aplicaciones=[
                {"cartera_uuid": a["cartera_uuid"], "valor": a["valor"]}
                for a in datos["aplicaciones"]
            ],
            fecha=datos.get("fecha"),
            medio=datos.get("medio", ""),
            referencia=datos.get("referencia", ""),
            observaciones=datos.get("observaciones", ""),
            valor_recibido=datos.get("valor_recibido"),
            perfil=PerfilCRUDService.perfil_de(request.user),
        )
        pagos = PagoCliente.objects.filter(pk__in=[p.pk for p in pagos]).select_related(
            "cartera", "registrado_por__user", "confirmado_por__user"
        )
        return Response(
            PagoClienteSerializer(pagos, many=True).data, status=status.HTTP_201_CREATED
        )

    @extend_schema(request=ReversarPagoSerializer, responses={200: PagoClienteSerializer})
    @action(
        detail=False,
        methods=["post"],
        url_path="reversar-pago",
        permission_classes=[IsAdminRole],
    )
    def reversar_pago(self, request):
        """
        POST /api/v1/clientes/cartera/reversar-pago/ -- solo ADMIN. Libera la factura (saldo y
        estado se restauran); el cobro queda REVERSADO y se conserva el rastro.
        """
        from apps.clientes.services.pagos_cartera_service import PagoCarteraService

        serializer = ReversarPagoSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        reverso = PagoCarteraService.reversar_pago(
            pago_uuid=serializer.validated_data["pago_uuid"],
            motivo=serializer.validated_data["motivo"],
            perfil=PerfilCRUDService.perfil_de(request.user),
        )
        return Response(PagoClienteSerializer(reverso).data)

    @extend_schema(responses={200: PagoClienteSerializer(many=True)})
    @action(detail=True, methods=["get"], url_path="historial-pagos")
    def historial_pagos(self, request, uuid=None):
        """
        GET /api/v1/clientes/cartera/{uuid}/historial-pagos/ -- pagos, aplicaciones y reversos de
        una factura. `uuid` puede ser el de la Cartera o el de la Factura de venta.
        """
        pagos = (
            PagoCliente.objects.filter(Q(cartera__uuid=uuid) | Q(cartera__factura_uuid=uuid))
            .select_related("cartera", "reversa_de", "registrado_por__user", "confirmado_por__user")
            .order_by("-fecha", "-id")
        )
        return Response(PagoClienteSerializer(pagos, many=True).data)

    # ── Comprobantes de pago hallados en el correo (solo ADMIN/OPERADOR) ──────────
    @extend_schema(responses={200: CandidatoSoporteSerializer(many=True)})
    @action(
        detail=True,
        methods=["get"],
        url_path="soportes-candidatos",
        permission_classes=[IsOperadorOrAdmin],
    )
    def soportes_candidatos(self, request, uuid=None):
        """
        GET .../{uuid}/soportes-candidatos/ -- soportes ya indexados por Bancos que podrian ser el
        pago de esta factura (uuid de Cartera o de Factura). Son candidatos: no cambian nada.
        """
        from apps.clientes.services.cartera_mail_service import CarteraMailService

        candidatos = CarteraMailService.candidatos(uuid)
        return Response(CandidatoSoporteSerializer(candidatos, many=True).data)

    @extend_schema(request=BuscarSoportesSerializer, responses={200: dict})
    @action(
        detail=True,
        methods=["post"],
        url_path="buscar-soportes",
        permission_classes=[IsOperadorOrAdmin],
    )
    def buscar_soportes(self, request, uuid=None):
        """
        POST .../{uuid}/buscar-soportes/ -- pide a Bancos/Maildigester revisar el buzon (solo
        lectura) y devuelve el resumen con los candidatos de esta factura.
        """
        from apps.clientes.services.cartera_mail_service import CarteraMailService

        entrada = BuscarSoportesSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        datos = entrada.validated_data
        try:
            resumen = CarteraMailService.buscar(
                uuid, datos.get("desde"), datos.get("hasta"), datos.get("buzon")
            )
        except ValidationError:
            raise
        except Exception:
            logger.exception("cartera: no se pudo consultar el buzon")
            return Response(
                {"detail": "No se pudo consultar el buzon de correo. Intente de nuevo."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        resumen["candidatos"] = CandidatoSoporteSerializer(resumen["candidatos"], many=True).data
        return Response(resumen)

    @extend_schema(
        request=ConfirmarSoporteSerializer, responses={201: SoportePagoCarteraSerializer}
    )
    @action(
        detail=False,
        methods=["post"],
        url_path="confirmar-soporte",
        permission_classes=[IsOperadorOrAdmin],
    )
    def confirmar_soporte(self, request):
        """
        POST .../confirmar-soporte/ -- confirmacion humana de un soporte del correo: registra el
        pago (una o varias facturas del mismo cliente) y congela la evidencia. Sin fecha en el
        comprobante se usa la de recepcion del correo. Despues intenta guardar el adjunto original.
        """
        from apps.clientes.services.cartera_mail_service import CarteraMailService

        entrada = ConfirmarSoporteSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        datos = entrada.validated_data
        evidencia = CarteraMailService.confirmar(
            soporte_uuid=datos["soporte_uuid"],
            aplicaciones=[
                {"cartera_uuid": a["cartera_uuid"], "valor": a["valor"]}
                for a in datos["aplicaciones"]
            ],
            fecha=datos.get("fecha"),
            medio=datos.get("medio", ""),
            referencia=datos.get("referencia", ""),
            observaciones=datos.get("observaciones", ""),
            perfil=PerfilCRUDService.perfil_de(request.user),
        )
        # Fuera de la transaccion del pago: si el buzon no responde, el pago ya es valido.
        evidencia = CarteraMailService.archivar_adjunto(evidencia)
        return Response(
            SoportePagoCarteraSerializer(evidencia).data, status=status.HTTP_201_CREATED
        )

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

        from apps.clientes.services.cartera_mail_service import CarteraMailService

        contenido = CarteraMailService.pdf_soporte(grupo)
        logger.info("cartera: descarga de soporte PDF grupo=%s usuario=%s", grupo, request.user.pk)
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

        from apps.clientes.models import SoportePagoCartera

        evidencia = SoportePagoCartera.objects.filter(grupo=grupo).first()
        if (
            evidencia is None
            or evidencia.adjunto_estado != "GUARDADO"
            or not evidencia.adjunto_original
        ):
            raise NotFound("Este pago no tiene un adjunto guardado.")
        logger.info("cartera: descarga de adjunto grupo=%s usuario=%s", grupo, request.user.pk)
        return FileResponse(
            evidencia.adjunto_original.open("rb"),
            as_attachment=True,
            filename=evidencia.nombre_adjunto or "soporte-pago.pdf",
        )

    @action(detail=True, methods=["get", "post"], url_path="notas")
    def notas(self, request, uuid=None):
        """
        GET /api/v1/clientes/cartera/{uuid}/notas/ — historial de notas.
        POST /api/v1/clientes/cartera/{uuid}/notas/ — agrega una nueva nota.
        Mision "Clientes + Cartera" seccion 29-30: notas de seguimiento,
        nunca reemplazan el campo `observaciones` legado de `Cartera`.
        """
        cartera = self.get_object()
        from apps.clientes.api.serializers import (
            CarteraNotaInputSerializer,
            CarteraNotaSerializer,
        )

        if request.method == "POST":
            serializer = CarteraNotaInputSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            perfil = PerfilCRUDService.perfil_de(request.user)
            try:
                self.cartera_service.agregar_nota(
                    cartera_uuid=cartera.uuid,
                    texto=serializer.validated_data["texto"],
                    usuario=perfil,
                    tipo=serializer.validated_data.get("tipo", "SEGUIMIENTO"),
                )
            except ValidationError as e:
                return Response(e.detail, status=status.HTTP_400_BAD_REQUEST)

        notas = CarteraSelector.get_notas(cartera_id=cartera.id)
        data = CarteraNotaSerializer(notas, many=True).data
        return Response(
            data, status=status.HTTP_201_CREATED if request.method == "POST" else status.HTTP_200_OK
        )

    def get_serializer_class(self):
        if self.action in ("create", "update", "partial_update"):
            return CarteraDetailSerializer
        return CarteraListSerializer

    def create(self, request, *args, **kwargs):
        """
        POST /api/v1/clientes/cartera/ — Registra nueva obligación de cuentas por cobrar.
        """
        serializer = CarteraDetailSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        cliente_id = serializer.validated_data.get("cliente")
        if hasattr(cliente_id, "pk"):
            cliente_id = cliente_id.pk
        cliente_obj = Cliente.objects.filter(id=cliente_id).only("id", "uuid").first()
        if not cliente_obj:
            raise NotFound("Cliente no encontrado.")

        # REGRESION (2026-09-12, hallazgo C-2): registrar_cartera() es un
        # get_or_create() idempotente pensado para sincronizacion ETL (unico
        # invocador real hoy es este mismo endpoint manual -- ver
        # docs/integration/CROSS_APP_FINDINGS.md). Si se reenvia el mismo
        # (cliente, numero_factura) desde el formulario "Nueva Obligacion",
        # la rama "not created" sobreescribia valor_pagado sin locking, sin
        # guarda de "ya PAGADA" y sin CarteraNota -- bypaseando por completo
        # registrar_abono(), la unica via de pago autorizada. Se corta el
        # bypass en el punto de entrada manual, sin tocar la semantica de
        # upsert de registrar_cartera() (cubierta por su propio test para
        # el uso ETL futuro).
        numero_factura = serializer.validated_data.get("numero_factura")
        ya_existe = Cartera.objects.filter(
            cliente_id=cliente_obj.id,
            numero_factura=numero_factura,
        ).exists()
        if ya_existe:
            return Response(
                {
                    "detail": f"Ya existe una obligacion de cartera para el cliente y numero de "
                    f'factura "{numero_factura}". Para registrar un pago, use "Abonar" '
                    f"sobre la obligacion existente."
                },
                status=status.HTTP_409_CONFLICT,
            )

        try:
            # BUG (2026-09-12, hallazgo lateral de C-2): registrar_cartera()
            # lee data["cliente_id"], pero serializer.validated_data trae la
            # clave "cliente" (instancia Cliente ya resuelta por el
            # PrimaryKeyRelatedField del ModelSerializer) -- sin este mapeo
            # explicito, cliente_id siempre era None y la creacion de CUALQUIER
            # obligacion nueva via este endpoint fallaba con "El cliente
            # especificado no existe.". Nunca se detecto porque el unico test
            # existente llamaba registrar_cartera() directamente a nivel de
            # servicio (con cliente_id ya correcto), no a traves del endpoint HTTP.
            cartera, created = self.cartera_service.registrar_cartera(
                data={
                    **serializer.validated_data,
                    "cliente_id": cliente_obj.id,
                },
            )
            out_serializer = CarteraDetailSerializer(cartera)
            http_status = status.HTTP_201_CREATED if created else status.HTTP_200_OK
            return Response(out_serializer.data, status=http_status)
        except ValidationError as e:
            return Response(e.detail, status=status.HTTP_400_BAD_REQUEST)

    def partial_update(self, request, uuid=None, *args, **kwargs):
        """
        PATCH /api/v1/clientes/cartera/{uuid}/ — Edita campos permitidos.
        Solo se permiten: fecha_vencimiento, observaciones, numero_factura.
        """
        cartera = self.get_object()
        ALLOWED = {"fecha_vencimiento", "observaciones", "numero_factura", "factura_uuid"}
        data = {k: v for k, v in request.data.items() if k in ALLOWED}
        if not data:
            return Response(
                {"detail": f"Solo se permiten editar: {', '.join(sorted(ALLOWED))}"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = CarteraDetailSerializer(cartera, data=data, partial=True)
        serializer.is_valid(raise_exception=True)
        updated = self.cartera_crud.update_cartera(cartera, serializer.validated_data)
        return Response(CarteraDetailSerializer(updated).data)

    def destroy(self, request, uuid=None, *args, **kwargs):
        """
        DELETE /api/v1/clientes/cartera/{uuid}/ — Elimina obligación.
        Solo permitido si estado_pago == SIN_PAGO (sin abonos aplicados).
        """
        cartera = self.get_object()
        if cartera.estado_pago != "SIN_PAGO":
            return Response(
                {
                    "detail": "Solo se puede eliminar una obligación con estado SIN_PAGO (sin abonos registrados)."
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            self.cartera_crud.delete_cartera(cartera)
            return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer, JSONRenderer],
        url_path="render-offcanvas/crear",
    )
    def render_offcanvas_crear(self, request):
        """GET /api/v1/clientes/cartera/render-offcanvas/crear/?cliente_uuid=<uuid>"""
        cliente_uuid = request.query_params.get("cliente_uuid")
        cliente = None
        if cliente_uuid:
            cliente = (
                Cliente.objects.filter(uuid=cliente_uuid)
                .only("id", "uuid", "razon_social", "numero_documento")
                .first()
            )
        return render_template_safe(
            {"cliente": cliente, "modo": "crear"},
            "clientes/offcanvas_crear_cartera.html",
            request=request,
        )

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer, JSONRenderer],
        url_path="render-offcanvas/abono-factura",
    )
    def render_offcanvas_abono_factura(self, request):
        """
        GET /api/v1/clientes/cartera/render-offcanvas/abono-factura/?factura_uuid=<uuid>

        Encuentra o crea un registro Cartera vinculado a la Factura de Venta
        y devuelve el offcanvas de abono. Si el cliente no esta vinculado,
        devuelve el offcanvas de creacion de Cartera con datos pre-rellenados.
        """
        from decimal import Decimal

        from django.utils import timezone as tz

        from apps.facturas.models import Factura

        factura_uuid = request.query_params.get("factura_uuid")
        if not factura_uuid:
            return Response({"error": "factura_uuid requerido"}, status=status.HTTP_400_BAD_REQUEST)

        factura = (
            Factura.objects.filter(uuid=factura_uuid, naturaleza="VENTA")
            .exclude(tipo=Factura.TipoFactura.NC)  # G2-01: una NC nunca es deuda
            .only(
                "id",
                "uuid",
                "numero",
                "total",
                "receptor_razon_social",
                "payment_due_date",
                "fecha_emision",
                "cliente_uuid",
                "estado_pago",
            )
            .first()
        )

        if not factura:
            return Response(
                {"error": "Factura de venta no encontrada"}, status=status.HTTP_404_NOT_FOUND
            )

        # 1. Buscar Cartera existente por referencia blanda factura_uuid
        cartera = (
            Cartera.objects.filter(factura_uuid=factura.uuid).select_related("cliente").first()
        )

        if not cartera and factura.cliente_uuid:
            # 2. Resolver cliente via UUID blando
            cliente = (
                Cliente.objects.filter(uuid=factura.cliente_uuid)
                .only("id", "uuid", "razon_social", "numero_documento", "dias_credito")
                .first()
            )

            if cliente:
                from apps.clientes.services.vencimiento import vence_para_cartera

                hoy = tz.now().date()
                cartera = Cartera.objects.create(
                    cliente=cliente,
                    numero_factura=factura.numero[:50],
                    factura_uuid=factura.uuid,
                    fecha_emision=(factura.fecha_emision.date() if factura.fecha_emision else hoy),
                    fecha_vencimiento=vence_para_cartera(factura, cliente, hoy),
                    valor_total=(factura.total or Decimal("0")),
                )

        if not cartera:
            # 3. Sin cliente vinculado: mostrar crear-cartera pre-rellenado
            context = {
                "cliente": None,
                "modo": "crear",
                "factura_prefill": {
                    "numero": factura.numero[:50],
                    "uuid": str(factura.uuid),
                    "total": str(factura.total),
                    "fecha_emision": str(factura.fecha_emision.date())
                    if factura.fecha_emision
                    else "",
                    "fecha_vencimiento": str(factura.payment_due_date)
                    if factura.payment_due_date
                    else "",
                },
            }
            return render_template_safe(
                context, "clientes/offcanvas_crear_cartera.html", request=request
            )

        context = self._contexto_abono(cartera)
        return render_template_safe(
            context, "clientes/offcanvas_abono_cartera.html", request=request
        )

    def _contexto_abono(self, cartera):
        """Contexto compartido por ambos endpoints render-offcanvas/abono*
        (seccion 26-29 de la mision "Clientes + Cartera"): dias vencida +
        historial de notas, ademas de los datos ya existentes."""
        from django.utils import timezone as tz

        dias_vencida = None
        if cartera.estado_pago != "PAGADA" and cartera.fecha_vencimiento:
            delta = (tz.now().date() - cartera.fecha_vencimiento).days
            if delta > 0:
                dias_vencida = delta
        return {
            "cartera": cartera,
            "cliente": cartera.cliente,
            "dias_vencida": dias_vencida,
            "notas": CarteraSelector.get_notas(cartera_id=cartera.id),
        }

    @action(
        detail=True,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer, JSONRenderer],
        url_path="render-offcanvas/abono",
    )
    def render_offcanvas_abono(self, request, uuid=None):
        """
        GET /api/v1/clientes/cartera/{uuid}/render-offcanvas/abono/
        """
        cartera = self.get_object()
        context = self._contexto_abono(cartera)
        return render_template_safe(
            context, "clientes/offcanvas_abono_cartera.html", request=request
        )
