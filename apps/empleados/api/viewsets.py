import calendar
import contextlib
import logging
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from uuid import UUID

from django.core.exceptions import ObjectDoesNotExist
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError
from django.db.models import Count, OuterRef, Q, Subquery, Sum
from django.http import Http404, HttpResponse
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.utils import OpenApiParameter, extend_schema, inline_serializer
from rest_framework import filters, serializers, status
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response

from apps.core.api.base import BaseModelViewSet
from apps.core.api.eliminacion import EliminacionEnCascadaMixin
from apps.core.api.mixins import ServiceErrorMixin
from apps.core.api.pagination import StandardResultsSetPagination
from apps.core.api.permissions import (
    HasRole,
    IsAdminOrOperadorReadOnly,
    IsAdminOrReadOnly,
    IsAdminRole,
)
from apps.core.api.renderers import SafeTemplateHTMLRenderer
from apps.core.datatable import ColumnFilter, ColumnFilterType, DataTableServer, DataTableSpec
from apps.core.formatting import formatear_cop
from apps.empleados.api.import_mixin import EmpleadoImportMixin
from apps.empleados.api.serializers import (
    ContratoNestedSerializer,
    DevengoSerializer,
    EmpleadoDetailSerializer,
    EmpleadoListSerializer,
    EmpleadoMasterCountSerializer,
    LiquidacionPrestacionSerializer,
    PeriodoNominaSerializer,
    ResolucionDIANSerializer,
)
from apps.empleados.choices import (
    AFP_CHOICES,
    ARL_CHOICES,
    EPS_CHOICES,
    MOTIVO_RETIRO_CHOICES,
    RIESGO_ARL_CHOICES,
)
from apps.empleados.models import (
    Contrato,
    Devengo,
    Empleado,
    LiquidacionPrestacion,
    PeriodoNomina,
    PlantillaLiquidacion,
    ResolucionDIAN,
)
from apps.empleados.services import (
    ContratoServiceMixin,
    DevengoServiceMixin,
    EmpleadoServiceMixin,
)
from apps.empleados.services.business_service import (
    NominaCalculationService,
    PeriodoNominaBusinessService,
    aplicar_politica_de_aprobacion,
)
from apps.empleados.services.liquidacion_formal import LiquidacionFormalService
from apps.empleados.services.liquidacion_pdf import LiquidacionPDFService
from apps.empleados.services.liquidacion_service import LiquidacionService
from apps.empleados.services.prima_nomina_service import (
    LiquidacionNominaService,
    PrimaCalculoService,
)
from apps.empleados.services.resolucion_alertas import alerta_resolucion_vigente
from apps.empleados.services.selectors import (
    ContratoSelector,
    DevengoSelector,
    EmpleadoSelector,
    PeriodoNominaSelector,
)
from apps.empresa.models import Empresa
from apps.perfil.services.crud_service import PerfilCRUDService

logger = logging.getLogger(__name__)

# Mensaje para el cliente cuando algo inesperado falla: el detalle real queda solo en el log.
DETALLE_EN_LOG = "Revise el registro del servidor para ver el detalle."


class EmpleadoViewSet(
    EliminacionEnCascadaMixin,
    ServiceErrorMixin,
    EmpleadoImportMixin,
    EmpleadoServiceMixin,
    BaseModelViewSet,
):
    """
    WARNING: v2.62.4: ViewSet para Empleados migrado a BaseModelViewSet.
    v3.6.1: UUID lookup field (AGENTS.md 14) - hereda lookup_field="uuid" de BaseModelViewSet.
    """

    queryset = Empleado.objects.none()
    permission_classes = [IsAdminOrReadOnly]
    pagination_class = StandardResultsSetPagination
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["numero_documento", "primer_nombre", "primer_apellido"]

    # Acciones que muestran nomina/salarios: VISOR no las ve.
    _ACCIONES_DE_NOMINA = (
        "con_nominas_dt",
        "con_liquidaciones_dt",
        "summary",
        "historial_nominas",
        "contrato_disponible",
    )

    def get_permissions(self):
        if getattr(self, "action", None) in self._ACCIONES_DE_NOMINA:
            return [IsAdminOrOperadorReadOnly()]
        return super().get_permissions()

    def get_queryset(self):
        """
        WARNING: v2.62.4: QuerySet optimizado usando service layer.
        """
        if self.action == "list":
            return self.get_qs_list()
        return self.get_qs_detail()

    def get_object(self):
        """
        v3.6.1: UUID lookup estricto (AGENTS.md Sec. 14).
        """
        try:
            return self.get_qs_detail()
        except Empleado.DoesNotExist as exc:
            lookup_value = self.kwargs.get(self.lookup_url_kwarg or self.lookup_field)
            raise NotFound(f"Empleado {lookup_value} no encontrado.") from exc

    def list(self, request, *args, **kwargs):
        """
        WARNING: v2.60: Listado paginado con formato DRF {count, results} para Tabulator Factory.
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

    def get_serializer_class(self):
        return EmpleadoListSerializer if self.action == "list" else EmpleadoDetailSerializer

    @extend_schema(
        parameters=[
            OpenApiParameter("numero_documento", str, required=True),
            OpenApiParameter("tipo_documento", str),
            OpenApiParameter("excluir_uuid", str, description="Colaborador que se esta editando"),
        ],
        responses=inline_serializer(
            "VerificarDocumentoEmpleado",
            {
                "existe": serializers.BooleanField(),
                "coincidencias": serializers.ListField(child=serializers.DictField()),
            },
        ),
    )
    @action(detail=False, methods=["get"], url_path="verificar-documento")
    def verificar_documento(self, request):
        """
        Rediseño UI (2026-10-29): validacion en tiempo real del formulario de colaborador.
        `existe` = mismo tipo y numero (el guardado lo rechazaria); `coincidencias` incluye
        tambien el mismo numero con otro tipo de documento (solo advertencia).
        """
        coincidencias = EmpleadoSelector.buscar_por_documento(
            request.query_params.get("numero_documento"),
            excluir_uuid=request.query_params.get("excluir_uuid"),
        )
        tipo = request.query_params.get("tipo_documento") or ""
        return Response(
            {
                "existe": any(c["tipo_documento"] == tipo for c in coincidencias),
                "coincidencias": coincidencias,
            }
        )

    @action(detail=False, methods=["post"], url_path="dt")
    def dt(self, request):
        """
        DataTables 3.x server-side (mismo patron ya validado en Ventas/
        Bancos/Facturas/Clientes/Proveedores/Compras/Gastos -- ver
        docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md). Reemplaza
        EmpleadoTable/EmpleadoTableView (django-tables2, retirados) para el
        directorio. `request` en serializer_context es requerido por
        EmpleadoListSerializer.get_foto_url() (URL absoluta).
        """
        base_qs = self.get_qs_list()

        spec = DataTableSpec(
            fields_map={1: "primer_nombre", 2: "estado", 3: "fecha_ingreso"},
            search_fields=["numero_documento", "primer_nombre", "primer_apellido"],
            base_qs=base_qs,
            serializer=EmpleadoListSerializer,
            column_filters={
                1: ColumnFilter("primer_nombre", ColumnFilterType.ICONTAINS),
                2: ColumnFilter("estado", ColumnFilterType.EXACT),
                3: ColumnFilter("fecha_ingreso", ColumnFilterType.DATE_RANGE),
            },
            serializer_context={"request": request},
        )
        return DataTableServer(spec).handle(request)

    @action(detail=False, methods=["post"], url_path="con-nominas/dt")
    def con_nominas_dt(self, request):
        """
        DataTables 3.x server-side para el panel Master del split-pane
        Master-Detail de "Nominas" (empleados con >=1 nomina registrada).
        Reemplaza NominaEmpleadoMasterTable/NominaMasterTableView
        (django-tables2, retirados). El panel Detail (historial de nominas
        del empleado seleccionado en el Master, #nomina-detail-panel) sigue
        en django-tables2 + HTMX -- no es un listado plano independiente,
        depende de la seleccion hecha en el Master.
        """
        base_qs = (
            Empleado.objects.filter()
            .annotate(total_nominas=Count("nominas", distinct=True))
            .filter(total_nominas__gt=0)
            .only("id", "uuid", "primer_nombre", "primer_apellido", "numero_documento")
        )
        spec = DataTableSpec(
            fields_map={0: "total_nominas"},
            search_fields=["primer_nombre", "primer_apellido", "numero_documento"],
            base_qs=base_qs,
            serializer=EmpleadoMasterCountSerializer,
        )
        return DataTableServer(spec).handle(request)

    @action(detail=False, methods=["post"], url_path="con-liquidaciones/dt")
    def con_liquidaciones_dt(self, request):
        """
        DataTables 3.x server-side para el panel Master del split-pane
        Master-Detail de "Liquidaciones" (TODOS los empleados, ordenados por
        total de liquidaciones). Reemplaza
        LiquidacionEmpleadoMasterTable/LiquidacionMasterTableView
        (django-tables2, retirados). El panel Detail (historial de
        liquidaciones del empleado seleccionado) sigue en django-tables2 +
        HTMX, mismo motivo que con_nominas_dt().
        """
        base_qs = (
            Empleado.objects.filter()
            .annotate(total_liquidaciones=Count("liquidaciones", distinct=True))
            .only("id", "uuid", "primer_nombre", "primer_apellido", "numero_documento")
        )
        spec = DataTableSpec(
            fields_map={0: "total_liquidaciones"},
            search_fields=["primer_nombre", "primer_apellido", "numero_documento"],
            base_qs=base_qs,
            serializer=EmpleadoMasterCountSerializer,
        )
        return DataTableServer(spec).handle(request)

    def create(self, request, *args, **kwargs):
        """
        WARNING: v2.40: Sobrescribir create para manejar errores de validacion.
        v3.7.4: Mejorado manejo de errores de validacion para JSON limpio.
        """
        try:
            # Validar datos del serializer primero
            serializer = self.get_serializer(data=request.data)
            serializer.is_valid(raise_exception=True)

            # Ejecutar perform_create (Service Layer)
            self.perform_create(serializer)

            # WARNING: Paso 4: Retornar respuesta con was_updated para listeners JS
            response_data = serializer.data
            response_data["was_updated"] = False
            response_data["message"] = "Empleado creado correctamente"

            headers = self.get_success_headers(response_data)
            return Response(response_data, status=status.HTTP_201_CREATED, headers=headers)

        except ValueError as e:
            logger.error(f"[EmpleadoViewSet] Error en create (ValueError): {str(e)}", exc_info=True)
            return Response(
                {
                    "error": str(e),
                    "detail": "No se pudo crear el empleado.",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        except serializers.ValidationError as e:
            logger.warning(f"[EmpleadoViewSet] Error de validacion en create: {e.detail}")
            # v3.7.4: Asegurarse de que detail sea JSON limpio, no string de Python
            detail_data = e.detail if isinstance(e.detail, dict) else str(e.detail)
            return Response(
                {"error": "Error de validacion", "detail": detail_data},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except IntegrityError as e:
            logger.error(
                f"[EmpleadoViewSet] Error de integridad en create: {str(e)}", exc_info=True
            )
            # Verificar si es un error de unicidad
            if "uniq_empleado_documento" in str(e):
                return Response(
                    {"error": "Ya existe un empleado con este tipo y numero de documento."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            return Response(
                {"error": "Error de integridad de datos", "detail": DETALLE_EN_LOG},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except Exception as e:
            logger.error(
                f"[EmpleadoViewSet] Error inesperado en create: {str(e)}",
                exc_info=True,
                stack_info=True,
            )
            return Response(
                {"error": "Error interno del servidor", "detail": DETALLE_EN_LOG},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    def perform_create(self, serializer):
        serializer.instance = self.service_crear_empleado(serializer)

    def update(self, request, *args, **kwargs):
        """
        WARNING: Paso 4: Sobrescribir update para devolver respuesta JSON con was_updated.
        Permite que los listeners JS distingan entre creacion y actualizacion.
        """
        partial = kwargs.pop("partial", False)
        instance = self.get_object()
        serializer = self.get_serializer(instance, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        self.perform_update(serializer)

        # WARNING: Paso 4: Devolver respuesta con was_updated para listeners JS
        response_data = serializer.data
        response_data["was_updated"] = True
        response_data["message"] = "Empleado actualizado correctamente"

        # PLAN_REDISENO_UX_NOMINA (F3): si este PATCH ejecuto un retiro
        # (EmpleadoBusinessService.actualizar_empleado() -> retirar_empleado()),
        # el resultado real (contrato cerrado, indemnizacion, liquidacion
        # generada o no) viaja en este atributo transitorio -- ver comentario
        # en business_service.py. Sin esto el frontend no puede distinguir
        # "retirado con liquidacion generada" de "retirado sin base de calculo".
        retiro_resultado = getattr(serializer.instance, "_retiro_resultado", None)
        if retiro_resultado is not None:
            response_data["retiro_resultado"] = retiro_resultado

        return Response(response_data, status=status.HTTP_200_OK)

    def partial_update(self, request, *args, **kwargs):
        """
        WARNING: Paso 4: Sobrescribir partial_update para devolver respuesta JSON con was_updated.
        """
        kwargs["partial"] = True
        return self.update(request, *args, **kwargs)

    def perform_update(self, serializer):
        """
        WARNING: v2.40: Al actualizar un empleado, si el estado cambia a RETIRADO,
        cancelar automaticamente todos los contratos activos.
        """
        serializer.instance = self.service_actualizar_empleado(serializer)

    @action(detail=False, methods=["get"], url_path="summary")
    def summary(self, request):
        summary = self.service_get_nomina_summary(request)
        if not summary:
            return Response({"error": "sin_datos"}, status=404)
        return Response(summary)

    @action(
        detail=True,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer, JSONRenderer],
        url_path="historial-nominas",
    )
    def historial_nominas(self, request, uuid=None):
        """
        WARNING: v2.60: Devuelve el HTML del historial de nominas para un empleado especifico (HTMX)
        o los datos JSON para Tabulator (paginacion remota).

        Endpoint: GET /api/v1/empleados/{id}/historial-nominas/

        Query params:
        - format=json: Retorna datos JSON para Tabulator (paginacion remota)
        - Sin format: Retorna template HTML del offcanvas

        Returns:
            Template HTML renderizado con el offcanvas del historial de nominas
            o JSON con datos paginados para Tabulator
        """
        empleado = self.get_object()

        # WARNING: v2.60: Si se solicita formato JSON, retornar datos para Tabulator
        format_param = request.query_params.get("format", "")
        if format_param == "json" or request.accepted_renderer.format == "json":
            # Usar el queryset optimizado del service layer. (Bug heredado del
            # CRM: llamaba self.get_historial_qs(), que solo existe en
            # DevengoServiceMixin -> AttributeError/500 en este ViewSet.)
            search = request.query_params.get("search", None)
            qs = DevengoSelector.get_historial(empleado.id, search=search)

            # Paginacion usando StandardResultsSetPagination
            paginator = StandardResultsSetPagination()
            page = paginator.paginate_queryset(qs, request)

            if page is not None:
                serializer = DevengoSerializer(page, many=True)
                return paginator.get_paginated_response(serializer.data)

            # Si no hay paginacion, retornar todos los resultados
            serializer = DevengoSerializer(qs, many=True)
            return Response(serializer.data)

        # WARNING: v2.60: Retornar template HTML del offcanvas
        context = {
            "empleado": empleado,
        }

        return Response(context, template_name="empleados/offcanvas_historial_nominas.html")

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer, JSONRenderer],
        url_path="gestor-offcanvas",
    )
    def gestor_offcanvas(self, request):
        """
        WARNING: Paso 4: Devuelve el HTML del formulario para HTMX Offcanvas (Zero Trust).
        Centraliza la entrega de templates para los modulos features/*.js
        """
        tipo = request.query_params.get("tipo", "empleado")
        obj_uuid = request.query_params.get("uuid")
        empleado_id = request.query_params.get("empleado")
        context = {}

        if tipo == "empleado":
            from apps.empresa.services.selectors import AreaSelector, SedeSelector

            resoluciones_activas = (
                ResolucionDIAN.objects.filter(vigente=True)
                .only(
                    "id",
                    "uuid",
                    "numero_resolucion",
                    "prefijo",
                    "fecha_fin",
                    "consecutivo",
                    "rango_hasta",
                )
                .order_by("-fecha_fin")
            )
            context.update(
                {
                    "EPS_CHOICES": EPS_CHOICES,
                    "AFP_CHOICES": AFP_CHOICES,
                    "ARL_CHOICES": ARL_CHOICES,
                    "RIESGO_ARL_CHOICES": RIESGO_ARL_CHOICES,
                    "motivo_retiro_choices": MOTIVO_RETIRO_CHOICES,
                    "sedes": SedeSelector.get_list(),
                    "areas": AreaSelector.get_list(),
                    "resoluciones_activas": resoluciones_activas,
                }
            )
            if obj_uuid:
                instance = self.selector_class.get_detail(obj_uuid)
                context["empleado"] = instance
                if request.query_params.get("mode") == "ver":
                    # Solo un contrato ACTIVO por empleado (constraint): la ficha lo resume sin salario
                    context["contrato_vigente"] = instance.contratos.filter(estado="ACTIVO").first()
                    return Response(
                        context, template_name="empleados/offcanvas_detalle_empleado.html"
                    )
                # PLAN_REDISENO_UX_NOMINA (F3): entrada guiada de "Finalizar
                # relacion laboral" -- reutiliza el MISMO formulario/
                # validacion/submit de editar empleado (no un asistente
                # paralelo), solo preselecciona Estado=RETIRADO y expande
                # los campos de retiro de una vez, en vez de obligar al
                # usuario a encontrar esa opcion dentro de "Editar".
                context["preseleccionar_retiro"] = request.query_params.get("modo") == "retiro"
                return Response(context, template_name="empleados/offcanvas_editar_empleado.html")
            return Response(context, template_name="empleados/offcanvas_crear_empleado.html")

        elif tipo == "contrato":
            if obj_uuid:
                contrato = self.contrato_selector.get_detail(obj_uuid)
                context["contrato"] = contrato
                context["empleado"] = contrato.empleado
                return Response(context, template_name="empleados/offcanvas_editar_contrato.html")
            if empleado_id:
                context["empleado"] = self.selector_class.get_by_id(empleado_id)
            return Response(context, template_name="empleados/offcanvas_crear_contrato.html")

        elif tipo == "devengo":
            if obj_uuid:
                devengo = self.devengo_selector.get_detail(obj_uuid)
                context["devengo"] = devengo
                context["empleado"] = devengo.empleado
                context["contrato"] = devengo.contrato
            if empleado_id:
                empleado = self.selector_class.get_by_id(empleado_id)
                context["empleado"] = empleado
                contrato_activo = self.contrato_selector.get_activo_for_empleado(
                    empleado.id,
                )
                if contrato_activo:
                    context["contrato"] = contrato_activo
            return Response(context, template_name="empleados/offcanvas_crear_devengo.html")

        elif tipo == "importar_empleados":
            # PLAN_IMPORTAR_EXPORTAR_EMPLEADOS_EXCEL_CSV_LOOP.md (LOOP 7) --
            # el wizard (subir/preview/confirmar) corre via AJAX propio
            # (empleado_import.js), no necesita contexto de DB adicional.
            return Response(context, template_name="empleados/offcanvas_importar_empleados.html")

        return Response({"error": "Tipo no valido"}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=["get"], url_path="contrato-disponible")
    def contrato_disponible(self, request, uuid=None):
        """
        WARNING: v2.40: Valida si el empleado tiene contrato activo disponible para nomina.
        Verifica que no exista ya un devengo para el periodo_mes actual.
        """

        empleado = self.get_object()

        # 1. Buscar contrato activo del empleado (WARNING: v2.40: Maquina de Estados - usar estado='ACTIVO')
        contrato_activo = self.contrato_selector.get_activo_for_empleado(
            empleado.id,
        )

        if not contrato_activo:
            return Response(
                {"disponible": False, "error": "El empleado no tiene un contrato activo"},
                status=status.HTTP_404_NOT_FOUND,
            )

        # WARNING: v2.40: Maquina de Estados - Validar que el contrato este ACTIVO
        if contrato_activo.estado != "ACTIVO":
            return Response(
                {
                    "disponible": False,
                    "error": f"El contrato no esta activo (estado: {contrato_activo.estado})",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # 2. Obtener periodo_mes actual (YYYY-MM) desde query params o usar el mes actual
        periodo_mes = request.query_params.get("periodo_mes", None)
        if not periodo_mes:
            # Si no se proporciona, usar el mes actual
            ahora = datetime.now()
            periodo_mes = ahora.strftime("%Y-%m")

        # Validar formato YYYY-MM
        try:
            datetime.strptime(periodo_mes, "%Y-%m")
        except ValueError:
            return Response(
                {
                    "disponible": False,
                    "error": f"Formato de periodo invalido: {periodo_mes}. Debe ser YYYY-MM",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # 3. Verificar que NO exista ya un devengo para ese empleado en ese periodo
        devengo_existente = self.devengo_selector.exists_for_periodo(
            empleado.id,
            periodo_mes,
        )

        if devengo_existente:
            return Response(
                {
                    "disponible": False,
                    "error": f"Ya existe una nomina registrada para el periodo {periodo_mes}",
                },
                status=status.HTTP_409_CONFLICT,
            )

        # 4. Retornar datos del contrato disponible
        return Response(
            {
                "disponible": True,
                "contrato": {
                    "id": contrato_activo.id,
                    "salario_mensual": str(contrato_activo.salario_mensual),
                    "auxilio_transporte": str(contrato_activo.auxilio_transporte or 0),
                    "prestamos_empresa": str(contrato_activo.prestamos_empresa or 0),
                    "tipo": contrato_activo.tipo,
                    "cargo": contrato_activo.cargo,
                    "estado": contrato_activo.estado,
                },
                "periodo_mes": periodo_mes,
            },
            status=status.HTTP_200_OK,
        )


class ContratoViewSet(
    EliminacionEnCascadaMixin, ServiceErrorMixin, ContratoServiceMixin, BaseModelViewSet
):
    """
    WARNING: v2.62.4: ViewSet para Contratos migrado a BaseModelViewSet.
    v3.6.1: UUID lookup field (AGENTS.md 14) - hereda lookup_field="uuid" de BaseModelViewSet.
    """

    queryset = Contrato.objects.none()
    serializer_class = ContratoNestedSerializer
    # WARNING: v2.40: Permitir subida de archivos PDF (opcional)
    permission_classes = [IsAdminOrOperadorReadOnly]
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ["empleado", "estado", "activo"]

    def get_queryset(self):
        """
        WARNING: v2.60: QuerySet optimizado usando service layer.
        """
        if self.action == "list":
            return self.get_qs_list()
        return self.get_qs_detail()

    def get_object(self):
        """
        v3.6.1: UUID lookup estricto (AGENTS.md Sec. 14).
        """
        try:
            return self.get_qs_detail()
        except Contrato.DoesNotExist as exc:
            lookup_value = self.kwargs.get(self.lookup_url_kwarg or self.lookup_field)
            raise NotFound(f"Contrato {lookup_value} no encontrado.") from exc

    @action(detail=False, methods=["post"], url_path="dt")
    def dt(self, request):
        """
        DataTables 3.x server-side (mismo patron ya validado en Ventas/
        Bancos/Facturas/Clientes/Proveedores/Compras/Gastos/Empleados -- ver
        docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md). Reemplaza
        ContratoTable/ContratoTableView (django-tables2, retirados). base_qs
        reutiliza get_qs_list() (mismo queryset que ya usa "list").
        """
        base_qs = self.get_qs_list()

        spec = DataTableSpec(
            fields_map={
                0: "empleado__primer_nombre",
                1: "tipo",
                2: "fecha_inicio",
                4: "salario_mensual",
                5: "estado",
            },
            search_fields=["empleado__primer_nombre", "empleado__primer_apellido", "cargo"],
            base_qs=base_qs,
            serializer=ContratoNestedSerializer,
            column_filters={
                0: ColumnFilter("empleado__primer_nombre", ColumnFilterType.ICONTAINS),
                1: ColumnFilter("tipo", ColumnFilterType.EXACT),
                2: ColumnFilter("fecha_inicio", ColumnFilterType.DATE_RANGE),
                4: ColumnFilter("salario_mensual", ColumnFilterType.NUMBER_RANGE),
                5: ColumnFilter("estado", ColumnFilterType.EXACT),
            },
        )
        return DataTableServer(spec).handle(request)

    def create(self, request, *args, **kwargs):
        """
        WARNING: v2.95: Sobrescribir create para manejar errores y validaciones.
        """
        try:
            # WARNING: [SEC-M6] Solo nombres de campo y tipo, no valores (salario y
            # demas datos del contrato son sensibles/PII).
            logger.info(
                f"[ContratoViewSet] Campos recibidos en create: {list(request.data.keys()) if hasattr(request.data, 'keys') else type(request.data).__name__}"
            )

            # Validar que el campo empleado este presente
            if "empleado" not in request.data:
                logger.error("[ContratoViewSet] Campo 'empleado' no encontrado en request.data")
                return Response(
                    {
                        "error": "Error de validacion",
                        "detail": {"empleado": ["Este campo es requerido."]},
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            # Ejecutar create del padre
            response = super().create(request, *args, **kwargs)

            # WARNING: Paso 4: Agregar was_updated a la respuesta para listeners JS
            if response.status_code == status.HTTP_201_CREATED:
                response_data = response.data
                if isinstance(response_data, dict):
                    response_data["was_updated"] = False
                    response_data["message"] = "Contrato creado correctamente"

            return response
        except serializers.ValidationError as e:
            logger.warning(f"[ContratoViewSet] Error de validacion en create: {str(e)}")
            # WARNING: v2.60: Error Boundary Pattern - Retornar formato JSON estructurado para UIManager
            error_detail = e.detail if hasattr(e, "detail") else str(e)
            if isinstance(error_detail, dict):
                return Response(error_detail, status=status.HTTP_400_BAD_REQUEST)
            # NUNCA str() directo sobre una lista de ErrorDetail: list.__str__ usa
            # repr() por elemento y filtra "ErrorDetail(string='...', code='...')"
            # crudo al usuario en vez del mensaje de validacion real (bug real
            # encontrado 2026-10-09 end-to-end: devengos/ tenia este mismo patron).
            mensaje = (
                " ".join(str(item) for item in error_detail)
                if isinstance(error_detail, list)
                else str(error_detail)
            )
            return Response(
                {"error": "Error de validacion en el contrato", "detail": mensaje},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except IntegrityError as e:
            logger.error(
                f"[ContratoViewSet] Error de integridad en create: {str(e)}", exc_info=True
            )
            # WARNING: v2.60: Error Boundary Pattern - Verificar si es un error de unicidad (contrato activo duplicado)
            error_str = str(e).lower()
            if "uniq_contrato_activo" in error_str:
                return Response(
                    {
                        "error": "Ya existe un contrato activo para este empleado.",
                        "detail": "Debe cancelar el contrato anterior antes de crear uno nuevo.",
                        "code": "duplicate_contrato",
                    },
                    status=status.HTTP_409_CONFLICT,
                )
            return Response(
                {
                    "error": "Error de integridad de datos",
                    "detail": "Verifique los datos ingresados.",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        except Exception as e:
            logger.error(f"[ContratoViewSet] Error inesperado en create: {str(e)}", exc_info=True)
            return Response(
                {
                    "error": "Ocurrio un error inesperado al procesar el contrato.",
                    "detail": DETALLE_EN_LOG,
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    def list(self, request, *args, **kwargs):
        """
        WARNING: v2.60: Listado paginado con formato DRF {count, results} para Tabulator Factory.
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

    def perform_create(self, serializer):
        """
        WARNING: v2.40: Usa service layer para crear contrato y garantizar unicidad.
        """
        # WARNING: DEBUG: Log de validated_data
        logger.info(
            f"[ContratoViewSet] validated_data en perform_create: {serializer.validated_data}"
        )

        empleado = serializer.validated_data.get("empleado")
        if not empleado:
            logger.error("[ContratoViewSet] Campo 'empleado' no encontrado en validated_data")
            raise DRFValidationError({"empleado": ["Este campo es requerido."]})

        # Validar que el empleado sea una instancia de Empleado
        if not isinstance(empleado, Empleado):
            logger.error(
                f"[ContratoViewSet] Campo 'empleado' no es una instancia de Empleado: {type(empleado)}"
            )
            raise DRFValidationError({"empleado": ["El empleado debe ser un ID valido."]})

        # Extraer datos del serializer (excluyendo empleado que ya esta validado)
        data = {k: v for k, v in serializer.validated_data.items() if k != "empleado"}
        data = self.service_preparar_datos_contrato(data)

        # Usar service layer para crear contrato
        try:
            contrato = self.service_gestionar_contrato(empleado, data)
            # Actualizar el serializer con la instancia creada
            serializer.instance = contrato
        except DRFValidationError as ve:
            # Re-lanzar ValidationError sin modificar
            raise ve
        except Exception as e:
            logger.error(f"[ContratoViewSet] Error en perform_create: {str(e)}", exc_info=True)
            raise DRFValidationError({"detail": ["Error al crear el contrato."]}) from e

    def update(self, request, *args, **kwargs):
        """
        WARNING: Paso 4: Sobrescribir update para devolver respuesta JSON con was_updated.
        Permite que los listeners JS distingan entre creacion y actualizacion.
        WARNING: v2.60: Error Boundary Pattern - Manejo de errores estandarizado.
        """
        try:
            partial = kwargs.pop("partial", False)
            instance = self.get_object()
            serializer = self.get_serializer(instance, data=request.data, partial=partial)
            serializer.is_valid(raise_exception=True)
            self.perform_update(serializer)

            # WARNING: Paso 4: Devolver respuesta con was_updated para listeners JS
            response_data = serializer.data
            response_data["was_updated"] = True
            response_data["message"] = "Contrato actualizado correctamente"

            return Response(response_data, status=status.HTTP_200_OK)
        except serializers.ValidationError as e:
            logger.warning(f"[ContratoViewSet] Error de validacion en update: {str(e)}")
            # WARNING: v2.60: Error Boundary Pattern - Retornar formato JSON estructurado para UIManager
            error_detail = e.detail if hasattr(e, "detail") else str(e)
            if isinstance(error_detail, dict):
                return Response(error_detail, status=status.HTTP_400_BAD_REQUEST)
            mensaje = (
                " ".join(str(item) for item in error_detail)
                if isinstance(error_detail, list)
                else str(error_detail)
            )
            return Response(
                {"error": "Error de validacion en el contrato", "detail": mensaje},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except IntegrityError as e:
            logger.error(
                f"[ContratoViewSet] Error de integridad en update: {str(e)}", exc_info=True
            )
            # WARNING: v2.60: Error Boundary Pattern - Verificar si es un error de unicidad
            error_str = str(e).lower()
            if "uniq_contrato_activo" in error_str:
                return Response(
                    {
                        "error": "Ya existe un contrato activo para este empleado.",
                        "detail": "Debe cancelar el contrato anterior antes de crear uno nuevo.",
                        "code": "duplicate_contrato",
                    },
                    status=status.HTTP_409_CONFLICT,
                )
            return Response(
                {
                    "error": "Error de integridad de datos",
                    "detail": "Verifique los datos ingresados.",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        except Exception as e:
            logger.error(f"[ContratoViewSet] Error inesperado en update: {str(e)}", exc_info=True)
            return Response(
                {
                    "error": "Ocurrio un error inesperado al procesar el contrato.",
                    "detail": DETALLE_EN_LOG,
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    def partial_update(self, request, *args, **kwargs):
        """
        WARNING: Paso 4: Sobrescribir partial_update para devolver respuesta JSON con was_updated.
        """
        kwargs["partial"] = True
        return self.update(request, *args, **kwargs)

    def perform_update(self, serializer):
        """
        WARNING: Paso 4: Metodo para actualizar contrato existente.
        Usa service layer para garantizar integridad.
        """
        instance = serializer.instance
        empleado = serializer.validated_data.get("empleado", instance.empleado)

        # Extraer datos del serializer (excluyendo empleado que ya esta validado)
        data = {k: v for k, v in serializer.validated_data.items() if k != "empleado"}
        data = self.service_preparar_datos_contrato(data, es_creacion=False)

        # Usar service layer para actualizar contrato
        try:
            contrato = self.service_gestionar_contrato(empleado, data, contrato_existente=instance)
            # Actualizar el serializer con la instancia actualizada
            serializer.instance = contrato
        except DRFValidationError as ve:
            raise ve
        except Exception as e:
            logger.error(f"[ContratoViewSet] Error en perform_update: {str(e)}", exc_info=True)
            raise DRFValidationError({"detail": ["Error al actualizar el contrato."]}) from e

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/crear",
    )
    def render_offcanvas_crear(self, request):
        """
        Endpoint HTMX para cargar offcanvas de creacion de contratos.
        - Con ?empleado=ID → modo directo (empleado pre-seleccionado)
        - Sin ?empleado    → modo independiente (selector de empleados activos)
        """
        empleado_id = request.query_params.get("empleado")

        if empleado_id:
            try:
                empleado = self.get_empleado_by_id(empleado_id)
            except Exception as e:
                logger.error(f"[ContratoViewSet] Empleado no encontrado: {str(e)}")
                return Response(
                    {"error": "Empleado no encontrado."},
                    status=status.HTTP_404_NOT_FOUND,
                )
            context = {
                "empleado": empleado,
                "contrato": None,
                "modo_independiente": False,
                # PLAN_REDISENO_UX_NOMINA (F3): aviso de desactivacion silenciosa
                # -- ver comentario en ContratoBusinessService.gestionar_contrato().
                "otro_contrato_activo": ContratoSelector.get_activo_for_empleado(empleado.id),
            }
        else:
            # Empleados que ya tienen contrato activo — se excluyen del selector.
            # Un empleado con contrato activo no puede recibir un segundo contrato activo.
            ya_contratados = Contrato.objects.filter(estado="ACTIVO").values_list(
                "empleado_id", flat=True
            )
            empleados_qs = (
                Empleado.objects.filter(estado="ACTIVO")
                .exclude(id__in=ya_contratados)
                .only("id", "primer_nombre", "primer_apellido", "numero_documento")
                .order_by("primer_apellido", "primer_nombre")
            )
            context = {
                "empleado": None,
                "contrato": None,
                "modo_independiente": True,
                "empleados_disponibles": empleados_qs,
            }

        return Response(context, template_name="empleados/offcanvas_crear_contrato.html")

    @action(
        detail=True,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/editar",
    )
    def render_offcanvas_editar(self, request, **kwargs):
        """
        Endpoint HTMX RESTful para cargar offcanvas de edicion de contratos.

        WARNING: v2.61: Feature-Sliced Architecture - Template dedicado para edicion
        - GET /api/v1/empleados/contratos/{id}/render-offcanvas/editar/  Modo edicion

        Returns:
            Template HTML: empleados/offcanvas_editar_contrato.html
        """

        try:
            contrato = self.get_object()
        except Contrato.DoesNotExist:
            logger.error(f"[ContratoViewSet] Contrato no encontrado: {kwargs.get('uuid')}")
            return Response({"error": "Contrato no encontrado."}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"[ContratoViewSet] Error al obtener contrato: {str(e)}", exc_info=True)
            return Response(
                {"error": "Error al cargar el contrato."},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        # PLAN_REDISENO_UX_NOMINA (F3): si el empleado tiene OTRO contrato
        # activo distinto a este, avisar -- reactivar este a ACTIVO lo
        # desactivaria en silencio (ver gestionar_contrato()).
        otro_contrato_activo = ContratoSelector.get_activo_for_empleado(contrato.empleado_id)
        if otro_contrato_activo and otro_contrato_activo.id == contrato.id:
            otro_contrato_activo = None

        context = {
            "contrato": contrato,
            "empleado": contrato.empleado,
            "otro_contrato_activo": otro_contrato_activo,
        }
        return Response(context, template_name="empleados/offcanvas_editar_contrato.html")

    @action(
        detail=True,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer, JSONRenderer],
        url_path="render-offcanvas/detalle",
    )
    def render_offcanvas_detalle(self, request, **kwargs):
        """
        Endpoint HTMX para cargar offcanvas de detalle de contrato.
        """
        try:
            contrato = self.get_object()
        except Http404, NotFound, ObjectDoesNotExist:
            return Response({"error": "No encontrado"}, status=status.HTTP_404_NOT_FOUND)

        context = {"contrato": contrato, "empleado": contrato.empleado}
        return Response(context, template_name="empleados/offcanvas_detalle_contrato.html")

    @action(detail=True, methods=["post"], url_path="cancelar")
    def cancelar(self, request, uuid=None):
        """
        WARNING: v2.40: Maquina de Estados - Cambia el estado de un contrato a INACTIVO.
        WARNING: v2.60: Error Boundary Pattern - Manejo de errores estandarizado.
        """
        try:
            contrato = self.get_object()
            if contrato.estado == "INACTIVO":
                return Response(
                    {
                        "error": "El contrato ya esta inactivo.",
                        "detail": "No se puede cancelar un contrato que ya esta inactivo.",
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            contrato = self.service_gestionar_contrato(
                contrato.empleado,
                {"estado": "INACTIVO"},
                contrato_existente=contrato,
            )

            serializer = self.get_serializer(contrato)
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            logger.error(f"[ContratoViewSet] Error al cancelar contrato: {str(e)}", exc_info=True)
            return Response(
                {
                    "error": "Ocurrio un error inesperado al cancelar el contrato.",
                    "detail": DETALLE_EN_LOG,
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @action(detail=True, methods=["get"], url_path="simular-liquidacion")
    def simular_liquidacion(self, request, uuid=None):
        """
        Simula la liquidacion de prestaciones sociales para un contrato a una fecha corte dada.
        """
        try:
            contrato = self.get_object()
            fecha_corte = request.query_params.get("fecha_corte")
            tipo_liquidacion = request.query_params.get("tipo_liquidacion", "DEFINITIVA")

            dias_salario_pendiente = request.query_params.get("dias_salario_pendiente", 0)
            indemnizacion = request.query_params.get("indemnizacion", 0)
            motivo_retiro = request.query_params.get("motivo_retiro")
            try:
                dias_salario_pendiente = (
                    int(dias_salario_pendiente) if dias_salario_pendiente else 0
                )
            except ValueError, TypeError:
                dias_salario_pendiente = 0
            try:
                indemnizacion = Decimal(str(indemnizacion)) if indemnizacion else Decimal("0.00")
            except ValueError, TypeError:
                indemnizacion = Decimal("0.00")

            if not fecha_corte:
                fecha_corte = date.today().isoformat()

            # mision auditoria nomina FASE 21 (2026-09-10): si se pasa
            # motivo_retiro, calcular la indemnizacion automaticamente (CST
            # art. 64) en vez de exigir que el caller la invente. `indemnizacion`
            # explicito sigue funcionando como override manual.
            indemnizacion_info = None
            if motivo_retiro:
                from django.utils.dateparse import parse_date

                fc = parse_date(fecha_corte) if isinstance(fecha_corte, str) else fecha_corte
                indemnizacion_info = NominaCalculationService.calcular_indemnizacion_despido(
                    contrato=contrato,
                    fecha_retiro=fc,
                    motivo_retiro=motivo_retiro,
                )
                if not request.query_params.get("indemnizacion"):
                    indemnizacion = indemnizacion_info["valor"]

            resultados = NominaCalculationService.calcular_liquidacion_prestaciones(
                contrato=contrato,
                tipo_liquidacion=tipo_liquidacion,
                fecha_corte=fecha_corte,
                dias_salario_pendiente=dias_salario_pendiente,
                indemnizacion=indemnizacion,
            )
            resultados.pop("formal", None)
            if indemnizacion_info:
                resultados["indemnizacion_detalle"] = indemnizacion_info

            # Convertir Decimal a String para JSONResponse
            for k, v in list(resultados.items()):
                if isinstance(v, Decimal):
                    resultados[k] = str(v)
            if resultados.get("indemnizacion_detalle"):
                resultados["indemnizacion_detalle"] = {
                    k: (str(v) if isinstance(v, Decimal) else v)
                    for k, v in resultados["indemnizacion_detalle"].items()
                }

            return Response(resultados, status=status.HTTP_200_OK)
        except (DRFValidationError, DjangoValidationError, ValueError) as e:
            # Reglas de negocio (p. ej. sin nominas registradas): el mensaje es para el usuario.
            detalle = e.detail if hasattr(e, "detail") else str(e)
            return Response(
                {"error": "Ocurrio un error al simular la liquidacion.", "detail": detalle},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except Exception as e:
            logger.error(f"[ContratoViewSet] Error al simular liquidacion: {str(e)}", exc_info=True)
            return Response(
                {"error": "Ocurrio un error al simular la liquidacion.", "detail": DETALLE_EN_LOG},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


class DevengoViewSet(
    EliminacionEnCascadaMixin, ServiceErrorMixin, DevengoServiceMixin, BaseModelViewSet
):
    """
    WARNING: v2.62.4: ViewSet para Nomina migrado a BaseModelViewSet.
    v3.6.1: UUID lookup field (AGENTS.md 14) - hereda lookup_field="uuid" de BaseModelViewSet.
    """

    queryset = Devengo.objects.none()
    serializer_class = DevengoSerializer
    permission_classes = [IsAdminOrOperadorReadOnly]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ["empleado", "anulado"]
    ordering_fields = ["fecha_pago", "periodo_mes", "id"]
    ordering = ["-fecha_pago", "-periodo_mes", "id"]

    def get_queryset(self):
        """
        WARNING: v4.8.0: QuerySet optimizado usando service layer con soporte Master-Detail.
        El parametro empleado_uuid filtra el historial del panel Detail.
        """
        if self.action == "list":
            queryset = self.get_qs_list()

            # v4.8.0: Master-Detail — filtrar por empleado en el panel Detail
            empleado_uuid = self.request.query_params.get("empleado_uuid")
            if empleado_uuid:
                queryset = queryset.filter(empleado__uuid=empleado_uuid)

            # Filtros de fecha para historial (mantiene compatibilidad v2.95)
            fecha_inicio = self.request.query_params.get("fecha_inicio")
            fecha_fin = self.request.query_params.get("fecha_fin")

            if fecha_inicio:
                try:
                    fecha_inicio_obj = datetime.strptime(fecha_inicio, "%Y-%m-%d").date()
                    queryset = queryset.filter(fecha_pago__gte=fecha_inicio_obj)
                except ValueError, TypeError:
                    logger.warning(
                        f"[DevengoViewSet] Formato de fecha_inicio invalido: {fecha_inicio}"
                    )

            if fecha_fin:
                try:
                    fecha_fin_obj = datetime.strptime(fecha_fin, "%Y-%m-%d").date()
                    queryset = queryset.filter(fecha_pago__lte=fecha_fin_obj)
                except ValueError, TypeError:
                    logger.warning(f"[DevengoViewSet] Formato de fecha_fin invalido: {fecha_fin}")

            return queryset

        return self.get_qs_detail()

    def get_object(self):
        """
        v3.6.1: UUID lookup estricto (AGENTS.md Sec. 14).
        """
        try:
            return self.get_qs_detail()
        except Devengo.DoesNotExist as exc:
            lookup_value = self.kwargs.get(self.lookup_url_kwarg or self.lookup_field)
            raise NotFound(f"Nomina {lookup_value} no encontrada.") from exc

    def list(self, request, *args, **kwargs):
        """
        WARNING: v2.60: Listado paginado con formato DRF {count, results} para Tabulator Factory.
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

    def create(self, request, *args, **kwargs):
        """
        WARNING: v2.60: Sobrescribir create con validacion estricta de duplicados (Zero Trust).
        Prohibe el Upsert automatico para proteger la evidencia legal de la nomina.
        Retorna errores en formato JSON para UIManager.handleError.

        WARNING: Validacion Preventiva: Verifica duplicados ANTES de validar serializer.
        Si existe una nomina para el mismo empleado y periodo, retorna error 409 Conflict.
        """
        try:
            # WARNING: [SEC-M6] Solo nombres de campo y tipo, no valores (montos de
            # devengo son datos salariales/PII).
            logger.info(
                f"[DevengoViewSet] Campos recibidos en create: {list(request.data.keys()) if hasattr(request.data, 'keys') else type(request.data).__name__}"
            )

            duplicate_error = self.service_validar_duplicado(request.data)
            if duplicate_error:
                return Response(duplicate_error, status=status.HTTP_409_CONFLICT)

            # Validar datos del serializer
            serializer = self.get_serializer(data=request.data)

            if not serializer.is_valid():
                # WARNING: v2.60: Capturar error de unicidad en non_field_errors si viene del modelo
                if "non_field_errors" in serializer.errors:
                    for error in serializer.errors["non_field_errors"]:
                        if "unique" in str(error).lower() or "duplicate" in str(error).lower():
                            return Response(
                                {
                                    "error": "Ya existe una nomina para este empleado, periodo y fecha de pago. Debe anular la nomina existente antes de crear una nueva.",
                                    "detail": "No se puede crear una nomina duplicada para el mismo empleado, periodo y fecha de pago. Puede registrar multiples nominas en el mismo mes usando diferentes fechas de pago.",
                                    "code": "duplicate_nomina",
                                },
                                status=status.HTTP_409_CONFLICT,
                            )

                # WARNING: v2.60: Retornar errores de validacion en formato estructurado para UIManager
                logger.warning(
                    f"[DevengoViewSet] Error de validacion en create: {serializer.errors}"
                )
                return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

            # Ejecutar perform_create que calcula valores y guarda (creacion nueva)
            self.perform_create(serializer)

            # WARNING: Paso 4: Retornar respuesta con was_updated para listeners JS
            headers = self.get_success_headers(serializer.data)
            response_data = {
                **serializer.data,
                "was_updated": False,
                "message": "Nomina creada correctamente",
            }
            return Response(response_data, status=status.HTTP_201_CREATED, headers=headers)

        except serializers.ValidationError as e:
            logger.warning(f"[DevengoViewSet] Error de validacion en create: {str(e)}")
            # WARNING: v2.60: Error Boundary Pattern - Retornar formato JSON estructurado para UIManager
            error_detail = e.detail if hasattr(e, "detail") else str(e)
            if isinstance(error_detail, dict):
                return Response(error_detail, status=status.HTTP_400_BAD_REQUEST)
            mensaje = (
                " ".join(str(item) for item in error_detail)
                if isinstance(error_detail, list)
                else str(error_detail)
            )
            return Response(
                {"error": "Error de validacion en la nomina", "detail": mensaje},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except ValueError as e:
            logger.error(f"[DevengoViewSet] Error en create (ValueError): {str(e)}", exc_info=True)
            return Response(
                {"error": str(e), "detail": "Error en los datos proporcionados."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except IntegrityError as e:
            logger.error(f"[DevengoViewSet] Error de integridad en create: {str(e)}", exc_info=True)
            # WARNING: v2.60: Error Boundary Pattern - Capturar error de unicidad especifico
            error_str = str(e).lower()
            if "uniq_nomina_per_empleado_periodo" in error_str or "unique constraint" in error_str:
                return Response(
                    {
                        "error": "Ya existe una nomina registrada para este empleado en el periodo seleccionado.",
                        "detail": "No se puede crear una nomina duplicada. Si desea modificarla, debe anular la nomina existente primero.",
                        "code": "duplicate_nomina",
                    },
                    status=status.HTTP_409_CONFLICT,
                )
            return Response(
                {
                    "error": "Error de integridad de datos",
                    "detail": "Verifique los datos ingresados.",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        except Exception as e:
            logger.error(f"[DevengoViewSet] Error inesperado en create: {str(e)}", exc_info=True)
            return Response(
                {
                    "error": "Ocurrio un error inesperado al procesar la nomina.",
                    "detail": DETALLE_EN_LOG,
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    def update(self, request, *args, **kwargs):
        """
        WARNING: v2.95: edicion real habilitada (antes bloqueada con 405 --
        "mantener inmutabilidad explicita"). Pedido explicito del usuario:
        permitir CRUD completo de nomina sin la restriccion previa. Reutiliza
        perform_update()/service_procesar_devengo() (ya existian, escritos
        para este flujo pero nunca alcanzables) -- recalcula todo con la
        misma Capa de Servicio que create(), excluyendose a si misma de las
        validaciones de duplicado/solapamiento. Una nomina ANULADA sigue sin
        poder editarse (guardia ya existente en
        DevengoBusinessService.procesar_devengo).

        No regenera el CUNE/XML de la transmision DIAN ya emitida -- ese
        comportamiento (editar valores sin reemitir el documento electronico)
        ya estaba implementado en procesar_devengo(instance=...) antes de
        este cambio, no se modifica aqui.
        """
        partial = kwargs.pop("partial", False)
        instance = self.get_object()

        try:
            duplicate_error = self.service_validar_duplicado(request.data, exclude_id=instance.pk)
            if duplicate_error:
                return Response(duplicate_error, status=status.HTTP_409_CONFLICT)

            serializer = self.get_serializer(instance, data=request.data, partial=partial)
            if not serializer.is_valid():
                logger.warning(
                    f"[DevengoViewSet] Error de validacion en update: {serializer.errors}"
                )
                return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

            self.perform_update(serializer)

            response_data = {
                **serializer.data,
                "was_updated": True,
                "message": "Nomina actualizada correctamente",
            }
            return Response(response_data, status=status.HTTP_200_OK)

        except serializers.ValidationError as e:
            logger.warning(f"[DevengoViewSet] Error de validacion en update: {str(e)}")
            error_detail = e.detail if hasattr(e, "detail") else str(e)
            if isinstance(error_detail, dict):
                return Response(error_detail, status=status.HTTP_400_BAD_REQUEST)
            mensaje = (
                " ".join(str(item) for item in error_detail)
                if isinstance(error_detail, list)
                else str(error_detail)
            )
            return Response(
                {"error": "Error de validacion en la nomina", "detail": mensaje},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except ValueError as e:
            logger.error(f"[DevengoViewSet] Error en update (ValueError): {str(e)}", exc_info=True)
            return Response(
                {"error": str(e), "detail": "Error en los datos proporcionados."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except IntegrityError as e:
            logger.error(f"[DevengoViewSet] Error de integridad en update: {str(e)}", exc_info=True)
            return Response(
                {
                    "error": "Error de integridad de datos",
                    "detail": "Verifique los datos ingresados.",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        except Exception as e:
            logger.error(f"[DevengoViewSet] Error inesperado en update: {str(e)}", exc_info=True)
            return Response(
                {
                    "error": "Ocurrio un error inesperado al actualizar la nomina.",
                    "detail": DETALLE_EN_LOG,
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    def partial_update(self, request, *args, **kwargs):
        kwargs["partial"] = True
        return self.update(request, *args, **kwargs)

    def perform_update(self, serializer):
        """
        WARNING: v2.60: Metodo para actualizar nomina existente (usado en logica de Upsert).
        Recalcula todos los valores usando la Capa de Servicio antes de guardar (Zero Trust).
        """
        serializer.instance = self.service_procesar_devengo(
            serializer, instance=serializer.instance
        )

    def perform_create(self, serializer):
        """
        WARNING: v2.40: Usa el service layer para calcular valores proporcionales antes de guardar.
        """
        serializer.instance = self.service_procesar_devengo(serializer)

    @action(detail=True, methods=["post"], url_path="anular")
    def anular(self, request, uuid=None):
        instance = self.get_object()
        devengo = self.service_anular_devengo(instance)
        return Response({"status": "Anulado correctamente", "id": devengo.id})

    @action(
        detail=True,
        methods=["post"],
        url_path="anular-contabilizada",
        permission_classes=[IsAdminRole],
    )
    def anular_contabilizada(self, request, uuid=None):
        """Anula una nomina aprobada o pagada con motivo y elimina su asiento (solo ADMIN)."""
        devengo = self.business_service_class.anular_contabilizada(
            self.get_object(),
            str(request.data.get("motivo") or ""),
            PerfilCRUDService.perfil_de(request.user),
        )
        return Response({"status": "Anulada", "id": devengo.id})

    @action(detail=True, methods=["post"], url_path="enviar-revision")
    def enviar_a_revision(self, request, uuid=None):
        """DEUDA-31: crea la SolicitudAprobacion individual de esta nomina
        (mismo patron que PeriodoNominaViewSet.enviar_a_revision())."""
        instance = self.get_object()
        from apps.approvals.models import SolicitudAprobacion

        devengo = self.service_enviar_revision_individual(instance)
        advertencias = aplicar_politica_de_aprobacion(
            SolicitudAprobacion.TipoDocumento.PAGO_NOMINA_INDIVIDUAL,
            devengo.uuid,
            PerfilCRUDService.perfil_de(request.user),
        )
        devengo.refresh_from_db()
        data = DevengoSerializer(devengo, context=self.get_serializer_context()).data
        if advertencias:
            data["advertencias"] = advertencias
        return Response(data)

    @action(detail=True, methods=["post"])
    def aprobar(self, request, uuid=None):
        """Igual que PeriodoNominaViewSet.aprobar(): nunca aprueba directo,
        siempre via el Centro de Aprobaciones del Dashboard."""
        return Response(
            {
                "error": "requiere_centro_aprobaciones",
                "message": (
                    "Esta nómina se aprueba desde el Centro de Aprobaciones "
                    "del Dashboard (requiere autorización del administrador), "
                    "no directamente desde Nómina."
                ),
            },
            status=status.HTTP_403_FORBIDDEN,
        )

    @action(detail=True, methods=["post"], url_path="marcar-pagado")
    def marcar_pagado(self, request, uuid=None):
        """DEUDA-31: registra el pago individual de esta nomina (requiere
        que ya este APROBADA)."""
        instance = self.get_object()
        fecha_pago_real = request.data.get("fecha_pago_real")
        devengo = self.service_marcar_pagado_individual(instance, fecha_pago_real=fecha_pago_real)
        return Response(DevengoSerializer(devengo, context=self.get_serializer_context()).data)

    @action(
        detail=False,
        methods=["post"],
        renderer_classes=[SafeTemplateHTMLRenderer, JSONRenderer],
        url_path="preview-calculo",
        permission_classes=[IsAdminOrOperadorReadOnly],
    )
    def preview_calculo(self, request):
        """
        WARNING: v2.60: Endpoint para previsualizar calculo de nomina en tiempo real (HTMX Partial).
        Devuelve un partial HTML con los valores calculados actualizados.
        """
        ERROR_TEMPLATE = "empleados/devengo_error_partial.html"
        PENDING_TEMPLATE = "empleados/devengo_pending_partial.html"

        try:
            contrato_id = request.data.get("contrato") or request.POST.get("contrato")
            dias_laborados = request.data.get("dias_laborados") or request.POST.get(
                "dias_laborados"
            )
            request.data.get("periodo_mes") or request.POST.get("periodo_mes")
            request.data.get("fecha_pago") or request.POST.get("fecha_pago")
            horas_trabajadas = request.data.get("horas_trabajadas") or request.POST.get(
                "horas_trabajadas"
            )

            # Estado transiente normal del formulario reactivo HTMX:
            # el contrato se carga async; si aún no llegó, devolvemos placeholder 200.
            if not contrato_id:
                return Response(
                    {"mensaje": "Seleccione un empleado para calcular el neto a pagar."},
                    status=status.HTTP_200_OK,
                    template_name=PENDING_TEMPLATE,
                )

            if not dias_laborados:
                return Response(
                    {"mensaje": "Ingrese los dias laborados para previsualizar el calculo."},
                    status=status.HTTP_200_OK,
                    template_name=PENDING_TEMPLATE,
                )

            # WARNING: v2.60: Zero Trust - Obtener contrato ACTIVO
            try:
                contrato = self.get_contrato_by_id(contrato_id)
                if contrato.estado != "ACTIVO" or not contrato.activo:
                    raise Contrato.DoesNotExist
            except Contrato.DoesNotExist:
                return Response(
                    {"error": "Contrato no encontrado o no esta activo."},
                    status=status.HTTP_404_NOT_FOUND,
                    template_name=ERROR_TEMPLATE,
                )

            # WARNING: v2.60: Validar dias laborados (permite decimales 0.5-30)
            try:
                dias_laborados = Decimal(str(dias_laborados))
            except ValueError, InvalidOperation:
                return Response(
                    {"error": "Los dias laborados deben ser un numero valido."},
                    status=status.HTTP_400_BAD_REQUEST,
                    template_name=ERROR_TEMPLATE,
                )

            if dias_laborados < Decimal("0.5"):
                return Response(
                    {"error": "Los dias laborados deben ser al menos 0.5."},
                    status=status.HTTP_400_BAD_REQUEST,
                    template_name=ERROR_TEMPLATE,
                )

            # WARNING: v2.60: Validar horas trabajadas si se proporciona
            horas_trabajadas_decimal = None
            if horas_trabajadas is not None:
                try:
                    horas_trabajadas_decimal = Decimal(str(horas_trabajadas))
                    if horas_trabajadas_decimal < 0:
                        return Response(
                            {"error": "Las horas trabajadas no pueden ser negativas."},
                            status=status.HTTP_400_BAD_REQUEST,
                            template_name=ERROR_TEMPLATE,
                        )
                except ValueError, InvalidOperation:
                    return Response(
                        {"error": "Las horas trabajadas deben ser un numero valido."},
                        status=status.HTTP_400_BAD_REQUEST,
                        template_name=ERROR_TEMPLATE,
                    )

            # WARNING: v2.60: Normalizacion de decimales usando Decimal para precision
            try:
                otros_devengos = Decimal(
                    str(
                        request.data.get("otros_devengos", 0)
                        or request.POST.get("otros_devengos", 0)
                        or 0
                    )
                )
                prestamos = Decimal(
                    str(request.data.get("prestamos", 0) or request.POST.get("prestamos", 0) or 0)
                )
                descuentos_operativos = Decimal(
                    str(
                        request.data.get("descuentos_operativos", 0)
                        or request.POST.get("descuentos_operativos", 0)
                        or 0
                    )
                )
            except (ValueError, InvalidOperation, TypeError) as e:
                return Response(
                    {"error": f"Error en formato de datos numericos: {str(e)}"},
                    status=status.HTTP_400_BAD_REQUEST,
                    template_name=ERROR_TEMPLATE,
                )

            if prestamos > 0:
                prestamo_disponible = Decimal(str(contrato.prestamos_empresa or 0))
                # Al editar, la cuota que esta nomina ya resto sigue disponible para ella.
                editada = request.data.get("devengo_uuid")
                if editada:
                    prestamo_disponible += (
                        Devengo.objects.filter(uuid=UUID(str(editada)), contrato=contrato)
                        .values_list("prestamo_abonado", flat=True)
                        .first()
                        or 0
                    )
                if prestamos > prestamo_disponible:
                    return Response(
                        {
                            "error": f"El monto a descontar ({formatear_cop(prestamos)}) supera el prestamo disponible en el contrato ({formatear_cop(prestamo_disponible)})."
                        },
                        status=status.HTTP_400_BAD_REQUEST,
                        template_name=ERROR_TEMPLATE,
                    )

            # WARNING: v2.60: Calcular usando NominaCalculationService.calcular_liquidacion (SSoT - Normativa Colombiana)
            def _get_decimal(key, default=0):
                val = request.data.get(key) or request.POST.get(key) or default
                # Un valor no numerico levanta InvalidOperation: el except externo responde 400.
                return Decimal(str(val))

            calculo = NominaCalculationService.calcular_liquidacion(
                contrato=contrato,
                dias_laborados=dias_laborados,
                horas_trabajadas=horas_trabajadas_decimal,
                otros_devengos=otros_devengos,
                prestamos=prestamos,
                descuentos_operativos=descuentos_operativos,
                horas_extras_diurnas=_get_decimal("horas_extras_diurnas"),
                horas_extras_nocturnas=_get_decimal("horas_extras_nocturnas"),
                recargo_nocturno_horas=_get_decimal("recargo_nocturno_horas"),
                recargo_festivo_horas=_get_decimal("recargo_festivo_horas"),
            )

            # WARNING: Error Boundary Pattern: Validar que el neto no sea negativo
            neto_pagar = Decimal(calculo["neto_pagar"])
            if neto_pagar < 0:
                return Response(
                    {
                        "error": f"El neto a pagar no puede ser negativo ({formatear_cop(neto_pagar)}). Revise los descuentos y prestamos."
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                    template_name=ERROR_TEMPLATE,
                )

            # Liquidaciones marcadas en el formulario: se suman al neto, discriminadas por concepto.
            uuids = (
                request.data.getlist("liquidaciones_uuid")
                if hasattr(request.data, "getlist")
                else list(request.data.get("liquidaciones_uuid") or [])
            )
            liquidaciones = None
            if uuids:
                try:
                    liquidaciones = LiquidacionNominaService.vista_previa(
                        contrato, uuids, request.data.get("devengo_uuid") or None
                    )
                except DjangoValidationError, ValueError:
                    liquidaciones = None
            if liquidaciones and liquidaciones["lineas"]:
                calculo = dict(calculo)
                calculo["neto_sin_liquidaciones"] = calculo["neto_pagar"]
                calculo["neto_pagar"] = str(Decimal(calculo["neto_pagar"]) + liquidaciones["total"])

            # Retornar partial HTML con los valores calculados
            context = {"calculo": calculo, "contrato": contrato, "liquidaciones": liquidaciones}

            return Response(context, template_name="empleados/devengo_calculo_partial.html")

        except ValueError as e:
            return Response(
                {"error": str(e)}, status=status.HTTP_400_BAD_REQUEST, template_name=ERROR_TEMPLATE
            )
        except (InvalidOperation, TypeError) as e:
            return Response(
                {"error": f"Error en formato de datos numericos: {str(e)}"},
                status=status.HTTP_400_BAD_REQUEST,
                template_name=ERROR_TEMPLATE,
            )
        except Exception as e:
            logger.error(f"[DevengoViewSet] Error en preview_calculo: {str(e)}", exc_info=True)
            return Response(
                {
                    "error": "Ocurrio un error inesperado al calcular la nomina.",
                    "detail": DETALLE_EN_LOG,
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
                template_name=ERROR_TEMPLATE,
            )

    @action(
        detail=False,
        methods=["get"],
        url_path="empleados-disponibles",
        permission_classes=[IsAdminOrOperadorReadOnly],
    )
    def empleados_disponibles(self, request):
        """
        GET /api/v1/empleados/devengos/empleados-disponibles/?fecha_inicio=YYYY-MM-DD&fecha_fin=YYYY-MM-DD
        Retorna empleados ACTIVOS con contrato activo que NO tienen nominas solapadas en ese rango.
        """

        fecha_inicio_str = request.query_params.get("fecha_inicio")
        fecha_fin_str = request.query_params.get("fecha_fin")

        if not fecha_inicio_str or not fecha_fin_str:
            return Response(
                {"error": "fecha_inicio y fecha_fin son requeridos"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            fecha_inicio = date.fromisoformat(fecha_inicio_str)
            fecha_fin = date.fromisoformat(fecha_fin_str)
        except ValueError, TypeError:
            return Response(
                {"error": "Formato de fecha invalido. Use YYYY-MM-DD."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if fecha_inicio > fecha_fin:
            return Response(
                {"error": "fecha_inicio no puede ser mayor que fecha_fin"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        empleados = EmpleadoSelector.get_disponibles_para_periodo(
            fecha_inicio=fecha_inicio, fecha_fin=fecha_fin
        )

        return Response(
            [
                {
                    "id": emp.id,
                    "uuid": str(emp.uuid),
                    "primer_nombre": emp.primer_nombre,
                    "primer_apellido": emp.primer_apellido,
                    "numero_documento": emp.numero_documento,
                    "nombre_completo": f"{emp.primer_nombre} {emp.primer_apellido}",
                }
                for emp in empleados
            ],
            status=status.HTTP_200_OK,
        )

    @action(
        detail=False,
        methods=["get"],
        url_path="ultimo-periodo",
        permission_classes=[IsAdminOrOperadorReadOnly],
    )
    def ultimo_periodo(self, request):
        """
        GET /api/v1/empleados/devengos/ultimo-periodo/?empleado=ID
        Retorna el ultimo devengo no anulado del empleado con fecha_inicio/fin garantizadas.
        Si el devengo es legacy (sin fechas), las deriva del periodo_mes.
        """

        empleado_id = request.query_params.get("empleado", "")
        if not empleado_id:
            return Response({"tiene_nominas": False, "ultimo": None})

        ultimo = (
            Devengo.objects.filter(empleado_id=empleado_id, anulado=False)
            .order_by("-fecha_fin", "-fecha_pago", "-periodo_mes")
            .only(
                "id",
                "periodo_mes",
                "fecha_inicio",
                "fecha_fin",
                "fecha_pago",
                "dias_laborados",
                "neto_pagar",
            )
            .first()
        )

        if not ultimo:
            return Response({"tiene_nominas": False, "ultimo": None})

        fi = ultimo.fecha_inicio
        ff = ultimo.fecha_fin
        if not fi or not ff:
            try:
                y, m = map(int, ultimo.periodo_mes.split("-"))
                fi = date(y, m, 1)
                ff = date(y, m, calendar.monthrange(y, m)[1])
            except Exception:
                fi = ff = None

        return Response(
            {
                "tiene_nominas": True,
                "ultimo": {
                    "id": ultimo.id,
                    "periodo_mes": ultimo.periodo_mes,
                    "fecha_inicio": str(fi) if fi else None,
                    "fecha_fin": str(ff) if ff else None,
                    "fecha_pago": str(ultimo.fecha_pago) if ultimo.fecha_pago else None,
                    "dias_laborados": str(ultimo.dias_laborados),
                    "neto_pagar": str(ultimo.neto_pagar),
                },
            }
        )

    @action(
        detail=False,
        methods=["get"],
        url_path="verificar-periodo",
        permission_classes=[IsAdminOrOperadorReadOnly],
    )
    def verificar_periodo(self, request):
        """
        GET /api/v1/empleados/devengos/verificar-periodo/?empleado=ID&periodo_mes=YYYY-MM
                                                          &dias=N&fecha_inicio=YYYY-MM-DD&fecha_fin=YYYY-MM-DD
        Detecta solapamiento exacto por rango de fechas.
        Retorna: puede_crear, conflictos[], dias_registrados, dias_disponibles.
        """

        empleado_id = request.query_params.get("empleado")
        periodo_mes = request.query_params.get("periodo_mes")
        dias_str = request.query_params.get("dias", "0")
        fecha_inicio = request.query_params.get("fecha_inicio")
        fecha_fin = request.query_params.get("fecha_fin")

        if not empleado_id or not periodo_mes:
            return Response(
                {
                    "puede_crear": True,
                    "conflictos": [],
                    "dias_registrados": "0",
                    "dias_disponibles": "31",
                }
            )

        qs_base = Devengo.objects.filter(
            empleado_id=empleado_id,
            anulado=False,
        )

        conflictos_qs = qs_base
        if fecha_inicio and fecha_fin:
            conflictos_qs = qs_base.filter(
                fecha_inicio__lte=fecha_fin,
                fecha_fin__gte=fecha_inicio,
            )
        else:
            conflictos_qs = qs_base.filter(periodo_mes=periodo_mes)

        conflictos_qs = conflictos_qs.only(
            "id", "uuid", "periodo_mes", "fecha_inicio", "fecha_fin", "dias_laborados"
        )

        conflictos = [
            {
                "id": c.id,
                "uuid": str(c.uuid),
                "periodo_mes": c.periodo_mes,
                "fecha_inicio": str(c.fecha_inicio) if c.fecha_inicio else None,
                "fecha_fin": str(c.fecha_fin) if c.fecha_fin else None,
                "dias_laborados": str(c.dias_laborados),
            }
            for c in conflictos_qs[:5]
        ]

        dias_registrados = qs_base.filter(periodo_mes=periodo_mes).aggregate(
            total=Sum("dias_laborados")
        )["total"] or Decimal("0")

        try:
            Decimal(str(dias_str))
        except Exception:
            Decimal("0")

        dias_disponibles = max(Decimal("0"), Decimal("31") - dias_registrados)
        puede_crear = len(conflictos) == 0

        return Response(
            {
                "puede_crear": puede_crear,
                "conflictos": conflictos,
                "dias_registrados": str(dias_registrados),
                "dias_disponibles": str(dias_disponibles),
            }
        )

    @action(
        detail=False,
        methods=["get"],
        url_path="empleados-con-nominas",
        permission_classes=[IsAdminOrOperadorReadOnly],
    )
    def empleados_con_nominas(self, request):
        """
        GET /api/v1/empleados/devengos/empleados-con-nominas/
        Retorna empleados que tienen al menos una nomina registrada, con info agregada
        (total nominas, ultimo periodo, ultimo neto) para la vista de lista por empleado.
        """

        counts = dict(
            Devengo.objects.all()
            .values("empleado_id")
            .annotate(cnt=Count("id"))
            .values_list("empleado_id", "cnt")
        )

        if not counts:
            return Response({"count": 0, "results": []})

        latest_sq = Devengo.objects.filter(
            empleado_id=OuterRef("id"),
        ).order_by("-fecha_pago", "-id")

        empleados_qs = (
            Empleado.objects.filter(
                id__in=counts.keys(),
            )
            .annotate(
                ultimo_neto=Subquery(latest_sq.values("neto_pagar")[:1]),
                ultimo_periodo=Subquery(latest_sq.values("periodo_mes")[:1]),
                ultimo_cargo=Subquery(latest_sq.values("contrato__cargo")[:1]),
            )
            .only("id", "uuid", "primer_nombre", "primer_apellido", "numero_documento")
            .order_by("primer_apellido", "primer_nombre")
        )

        search = request.query_params.get("search", "").strip()
        if search:
            empleados_qs = empleados_qs.filter(
                Q(primer_nombre__icontains=search)
                | Q(primer_apellido__icontains=search)
                | Q(numero_documento__icontains=search)
            )

        results = [
            {
                "empleado_id": emp.id,
                "empleado_uuid": str(emp.uuid),
                "empleado_nombre": f"{emp.primer_nombre} {emp.primer_apellido}",
                "empleado_documento": emp.numero_documento,
                "cargo": emp.ultimo_cargo or "",
                "total_nominas": counts.get(emp.id, 0),
                "ultimo_periodo": emp.ultimo_periodo or "",
                "ultimo_neto": str(emp.ultimo_neto or "0.00"),
            }
            for emp in empleados_qs
        ]

        return Response({"count": len(results), "results": results})

    @action(
        detail=False,
        methods=["get"],
        url_path="info-empleado",
        permission_classes=[IsAdminOrOperadorReadOnly],
    )
    def info_empleado(self, request):
        """
        GET /api/v1/empleados/devengos/info-empleado/?empleado=ID
        Retorna contrato activo + datos del empleado para el formulario unificado de nomina.
        """
        empleado_param = request.query_params.get("empleado")
        if not empleado_param:
            return Response({"error": "empleado es requerido"}, status=status.HTTP_400_BAD_REQUEST)

        # WARNING [fix 2026-09-10]: este endpoint recibe DOS formas distintas
        # de 'empleado' segun el caller en devengo_editor.js -- UUID desde
        # _cargarInfoEmpleadoPreseleccionado() (Master-Detail / flujo con
        # periodo), PK entero desde cargarInfoEmpleado() (dropdown clasico,
        # selectEmp.value = emp.id). El filtro solo aceptaba UUID: con un PK
        # entero, Postgres no podia castearlo a uuid y esto devolvia 500 en
        # vez de 404 -- "crear nomina" quedaba roto para cualquier empleado
        # elegido desde el dropdown clasico, aunque su contrato SI existiera
        # (nunca se llegaba a verificar el contrato porque la busqueda del
        # empleado ya fallaba). Mismo criterio UUID-o-PK que UUIDOrPKRelatedField.
        param_str = str(empleado_param).strip()
        qs = Empleado.objects.filter(estado="ACTIVO").only(
            "id",
            "uuid",
            "primer_nombre",
            "primer_apellido",
            "numero_documento",
            "eps",
            "afp",
            "arl",
        )
        try:
            if "-" in param_str and not param_str.isdigit():
                emp = qs.get(uuid=param_str)
            else:
                emp = qs.get(pk=int(param_str))
        except Empleado.DoesNotExist, ValueError, TypeError:
            return Response({"error": "Empleado no encontrado"}, status=status.HTTP_404_NOT_FOUND)

        contrato = ContratoSelector.get_activo_for_empleado(emp.id)
        if not contrato:
            return Response(
                {"error": "El empleado no tiene contrato activo"}, status=status.HTTP_404_NOT_FOUND
            )

        eps_map = dict(EPS_CHOICES)
        afp_map = dict(AFP_CHOICES)
        arl_map = dict(ARL_CHOICES)

        return Response(
            {
                "empleado": {
                    "id": emp.id,
                    "nombre_completo": f"{emp.primer_nombre} {emp.primer_apellido}",
                    "numero_documento": emp.numero_documento,
                    "eps_label": eps_map.get(emp.eps, emp.eps),
                    "afp_label": afp_map.get(emp.afp, emp.afp),
                    "arl_label": arl_map.get(emp.arl, emp.arl),
                },
                "contrato": {
                    "id": contrato.id,
                    "uuid": str(contrato.uuid),
                    "tipo": contrato.tipo,
                    "cargo": contrato.cargo or "",
                    "salario_mensual": str(contrato.salario_mensual),
                    "auxilio_transporte": str(contrato.auxilio_transporte),
                    "horas_semanales": contrato.horas_semanales or 42,
                },
            },
            status=status.HTTP_200_OK,
        )

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/crear",
        permission_classes=[IsAdminOrOperadorReadOnly],
    )
    def render_offcanvas_crear(self, request):
        """
        Endpoint HTMX para renderizar el formulario de creacion de devengos.
        """

        context = {}
        empleado_param = request.query_params.get("empleado")

        if empleado_param:
            try:
                empleado = EmpleadoSelector.get_detail(empleado_param)
                context["empleado"] = empleado
                contrato_activo = ContratoSelector.get_activo_for_empleado(empleado.id)
                if contrato_activo:
                    context["contrato"] = contrato_activo
            except Empleado.DoesNotExist:
                pass

        # mision auditoria nomina "correccion arquitectonica" (2026-09-10):
        # contexto de PeriodoNomina cuando se abre "Liquidar" desde la pantalla
        # de un periodo especifico -- el periodo es SOLO informativo/de
        # vinculacion (FASE 12), nunca determina dias_laborados (el usuario
        # siempre puede sobreescribirlo: ver mas abajo, solo son defaults).
        periodo_param = request.query_params.get("periodo")
        if periodo_param:
            with contextlib.suppress(PeriodoNomina.DoesNotExist):
                context["periodo"] = PeriodoNominaSelector.get_detail(periodo_param)

        # Inject defaults if present
        context["periodo_mes_default"] = request.query_params.get("periodo_mes", "")
        context["fecha_inicio_default"] = request.query_params.get("fecha_inicio", "")
        context["fecha_fin_default"] = request.query_params.get("fecha_fin", "")
        context["fecha_pago_default"] = request.query_params.get("fecha_pago", "")
        context["dias_laborados_default"] = request.query_params.get("dias_laborados", "")

        # Auditoria 2026-10-09: si se liquida desde un periodo especifico, el
        # usuario ya eligio sus fechas al crear el PeriodoNomina -- obligarlo a
        # volver a escribirlas (y a calcular los dias a mano) en este segundo
        # formulario es trabajo redundante. Se usan como DEFAULT editable
        # (campo sigue siendo manual, igual que antes), nunca se fuerza.
        periodo_obj = context.get("periodo")
        if periodo_obj:
            if not context["fecha_inicio_default"]:
                context["fecha_inicio_default"] = periodo_obj.fecha_inicio.isoformat()
            if not context["fecha_fin_default"]:
                context["fecha_fin_default"] = periodo_obj.fecha_fin.isoformat()
            if not context["fecha_pago_default"]:
                context["fecha_pago_default"] = periodo_obj.fecha_pago.isoformat()
            if not context["dias_laborados_default"]:
                context["dias_laborados_default"] = str(
                    (periodo_obj.fecha_fin - periodo_obj.fecha_inicio).days + 1
                )
            if not context["periodo_mes_default"]:
                context["periodo_mes_default"] = periodo_obj.periodo_mes

        return Response(context, template_name="empleados/offcanvas_crear_devengo.html")

    @action(
        detail=True,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/editar",
        permission_classes=[IsAdminOrOperadorReadOnly],
    )
    def render_offcanvas_editar(self, request, uuid=None):
        """
        Endpoint HTMX para renderizar el formulario de edicion de devengos.
        Reutiliza offcanvas_crear_devengo.html -- el contexto `devengo`
        activa el modo edicion (pre-llenado, boton -> PATCH, empleado fijo).
        """
        instance = self.get_object()
        context = {
            "devengo": instance,
            "empleado": instance.empleado,
            "contrato": instance.contrato,
        }
        if instance.periodo_id:
            context["periodo"] = instance.periodo
        return Response(context, template_name="empleados/offcanvas_crear_devengo.html")

    @action(
        detail=True,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/detalle",
        permission_classes=[IsAdminOrOperadorReadOnly],
    )
    def render_offcanvas_detalle(self, request, uuid=None):
        """
        GET /api/v1/empleados/devengos/<uuid>/render-offcanvas/detalle/

        WARNING [feature 2026-09-10]: antes reutilizaba offcanvas_crear_devengo.html
        (el mismo formulario editable) solo para "ver" un devengo -- no habia
        vista de solo lectura real, ni forma de generar el desprendible en
        PDF desde la UI. Devengo es inmutable tras crearse (update/
        partial_update -> 405), asi que esta vista es puramente informativa:
        empleado, contrato, periodo, devengados y deducciones DESGLOSADOS por
        concepto (nunca solo "deducciones: $X"), con enlace al PDF.
        """
        instance = self.get_object()
        total_devengado = (
            instance.salario_base
            + instance.auxilio_transporte
            + instance.otros_devengos
            + instance.valor_horas_extras
        )
        return Response(
            {
                "devengo": instance,
                "empleado": instance.empleado,
                "contrato": instance.contrato,
                "total_devengado": total_devengado,
                "revision": DevengoSelector.revision_por_devengo([instance])[instance.id],
            },
            template_name="empleados/offcanvas_detalle_devengo.html",
        )

    @action(
        detail=True,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="pdf",
        permission_classes=[IsAdminOrOperadorReadOnly],
    )
    def pdf(self, request, uuid=None):
        """
        GET /api/v1/empleados/devengos/<uuid>/pdf/
        Desprendible de nomina -- documento HTML listo para imprimir/guardar
        como PDF, para enviar al empleado. Mismo patron ya probado en
        LiquidacionPrestacionViewSet.pdf() (liquidacion_pdf.html).
        """
        try:
            devengo = (
                Devengo.objects.filter()
                .select_related("empleado", "contrato", "periodo")
                .get(uuid=uuid)
            )
        except Devengo.DoesNotExist:
            return Response({"error": "Nomina no encontrada"}, status=status.HTTP_404_NOT_FOUND)

        total_devengado = (
            devengo.salario_base
            + devengo.auxilio_transporte
            + devengo.otros_devengos
            + devengo.valor_horas_extras
        )
        total_deducciones = (
            devengo.salud_empleado
            + devengo.pension_empleado
            + devengo.prestamos
            + devengo.descuentos_operativos
        )
        context = {
            "devengo": devengo,
            "empleado": devengo.empleado,
            "contrato": devengo.contrato,
            "total_devengado": total_devengado,
            "total_deducciones": total_deducciones,
            "empresa": Empresa.get_solo(),
        }
        return Response(context, template_name="empleados/devengo_pdf.html")


_RESOLUCION_LIST_FIELDS = (
    "id",
    "uuid",
    "numero_resolucion",
    "prefijo",
    "rango_desde",
    "rango_hasta",
    "consecutivo",
    "fecha_resolucion",
    "fecha_inicio",
    "fecha_fin",
    "vigente",
    "clave_tecnica",
)


class ResolucionDIANViewSet(EliminacionEnCascadaMixin, ServiceErrorMixin, BaseModelViewSet):
    """
    ViewSet para configuracion de Resoluciones DIAN para nomina electronica.
    """

    serializer_class = ResolucionDIANSerializer
    permission_classes = [IsAdminOrReadOnly]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["numero_resolucion", "prefijo"]

    def get_queryset(self):
        return (
            ResolucionDIAN.objects.filter()
            .only(*_RESOLUCION_LIST_FIELDS)
            .order_by("-vigente", "-fecha_inicio")
        )

    @action(detail=False, methods=["post"], url_path="dt")
    def dt(self, request):
        """
        DataTables 3.x server-side (mismo patron ya validado en Ventas/
        Bancos/Facturas/Clientes/Proveedores/Compras/Gastos/Empleados -- ver
        docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md). Reemplaza
        ResolucionDIANTable/ResolucionDIANTableView de Empleados
        (django-tables2, retirados) -- distinta de
        apps.gastos.api.viewsets.ResolucionDIANViewSet.dt() (misma
        estructura, otro dominio: nomina electronica vs. gastos).
        """
        base_qs = self.get_queryset()

        spec = DataTableSpec(
            fields_map={
                0: "numero_resolucion",
                1: "prefijo",
                3: "consecutivo",
                5: "vigente",
            },
            search_fields=["numero_resolucion", "prefijo"],
            base_qs=base_qs,
            serializer=ResolucionDIANSerializer,
            column_filters={
                0: ColumnFilter("numero_resolucion", ColumnFilterType.ICONTAINS),
                1: ColumnFilter("prefijo", ColumnFilterType.ICONTAINS),
                3: ColumnFilter("consecutivo", ColumnFilterType.NUMBER_RANGE),
                4: ColumnFilter("fecha_fin", ColumnFilterType.DATE_RANGE),
                5: ColumnFilter("vigente", ColumnFilterType.EXACT),
            },
        )
        return DataTableServer(spec).handle(request)

    @extend_schema(
        responses=inline_serializer(
            "AlertaResolucionVigente",
            {
                "nivel": serializers.CharField(),
                "mensaje": serializers.CharField(),
                "numeros_disponibles": serializers.IntegerField(required=False),
                "dias_para_vencer": serializers.IntegerField(required=False),
                "resolucion": serializers.DictField(allow_null=True),
            },
        )
    )
    @action(detail=False, methods=["get"], url_path="alerta-vigente")
    def alerta_vigente(self, request):
        """Rediseño UI (2026-10-29): aviso de la resolucion que numera hoy (vencimiento o
        consecutivos por agotarse) para el banner de Periodos y Pagos de nomina."""
        return Response(alerta_resolucion_vigente())

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/crear",
        permission_classes=[IsAuthenticated],
    )
    def render_offcanvas_crear(self, request):
        """
        GET /api/v1/empleados/resoluciones-dian/render-offcanvas/crear/
        """
        return Response({}, template_name="empleados/offcanvas_crear_resolucion.html")


_LIQUIDACION_LIST_FIELDS = (
    "id",
    "uuid",
    "empleado",
    "contrato",
    "tipo_liquidacion",
    "fecha_corte",
    "dias_base_calculo",
    "base_salarial",
    "valor_total",
    "estado",
    "causa_liquidacion",
    "cargo",
    "elaborado_por",
    "desglose_conceptos",
    "plantilla",
    "plantilla_snapshot",
    *LiquidacionFormalService.CAMPOS_MODELO,
)
_LIQUIDACION_LIST_TRAVERSALS = (
    "plantilla__uuid",
    "empleado__id",
    "empleado__uuid",
    "empleado__primer_nombre",
    "empleado__primer_apellido",
    "contrato__id",
    "contrato__uuid",
    "contrato__cargo",
    "contrato__tipo",
)


def _advertencias_liquidacion(liq) -> list[str]:
    """Lo que conviene revisar antes de pagar una liquidacion dentro de una nomina."""
    avisos = []
    if liq.dias_salario_pendientes:
        avisos.append(
            f"Incluye {liq.dias_salario_pendientes} días de salario pendiente: verifique que esta nómina "
            "no los pague también en sus días laborados."
        )
    if liq.indemnizacion:
        avisos.append(
            "Incluye indemnización, que no tiene cuenta contable definida: la nómina quedará en "
            "revisión manual de Contabilidad hasta que se defina."
        )
    return avisos


class LiquidacionPrestacionViewSet(EliminacionEnCascadaMixin, ServiceErrorMixin, BaseModelViewSet):
    """
    ViewSet para registro de Liquidaciones de Prestaciones Sociales.
    """

    serializer_class = LiquidacionPrestacionSerializer
    permission_classes = [IsAdminOrOperadorReadOnly]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    search_fields = [
        "empleado__primer_nombre",
        "empleado__primer_apellido",
        "empleado__numero_documento",
    ]

    def get_queryset(self):

        qs = (
            LiquidacionPrestacion.objects.filter()
            .select_related("empleado", "contrato")
            .only(*_LIQUIDACION_LIST_FIELDS, *_LIQUIDACION_LIST_TRAVERSALS)
            .order_by("-fecha_corte")
        )

        # Filtro opcional por empleado (usado por Detail panel del Master-Detail)
        empleado_uuid = self.request.query_params.get("empleado_uuid")
        if empleado_uuid:
            qs = qs.filter(empleado__uuid=empleado_uuid)

        return qs

    # Los montos, dias, desglose, empleado y contrato los calcula create() con
    # NominaCalculationService: despues de creada solo se anotan observaciones.
    CAMPOS_EDITABLES = frozenset({"observaciones"})

    def update(self, request, *args, **kwargs):
        no_editables = sorted(set(request.data) - self.CAMPOS_EDITABLES)
        if no_editables:
            raise DRFValidationError(
                {
                    campo: "Una liquidacion calculada no se edita; eliminela y genere otra."
                    for campo in no_editables
                }
            )
        kwargs["partial"] = True
        return super().update(request, *args, **kwargs)

    def create(self, request, *args, **kwargs):
        """
        POST /api/v1/empleados/liquidaciones-prestaciones/
        Calcula dias/base/valor ANTES de llamar is_valid() para que el serializer
        reciba todos los campos requeridos del modelo.
        El form envia: empleado_id, contrato_id, tipo_liquidacion, fecha_corte.
        """

        contrato_id = request.data.get("contrato_id")
        fecha_corte = request.data.get("fecha_corte")
        tipo_liq = request.data.get("tipo_liquidacion", "LIQUIDACION_DEFINITIVA")

        # Nuevos parametros opcionales
        dias_salario_pendiente = request.data.get("dias_salario_pendiente", 0)
        indemnizacion = request.data.get("indemnizacion", 0)
        observaciones = request.data.get("observaciones", "")

        try:
            dias_salario_pendiente = int(dias_salario_pendiente) if dias_salario_pendiente else 0
        except ValueError, TypeError:
            dias_salario_pendiente = 0

        try:
            indemnizacion = Decimal(str(indemnizacion)) if indemnizacion else Decimal("0.00")
        except ValueError, TypeError:
            indemnizacion = Decimal("0.00")

        if not contrato_id or not fecha_corte:
            return Response(
                {"detail": "contrato_id y fecha_corte son requeridos."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # DSV: verificar que el contrato exista
        try:
            contrato = (
                Contrato.objects.filter(id=int(contrato_id))
                .only(
                    "id",
                    "uuid",
                    "tipo",
                    "estado",
                    "salario_mensual",
                    "auxilio_transporte",
                    "fecha_inicio",
                    "prestamos_empresa",
                )
                .get()
            )
        except Contrato.DoesNotExist, ValueError, TypeError:
            return Response(
                {"detail": "Contrato no encontrado."},
                status=status.HTTP_404_NOT_FOUND,
            )

        # mision auditoria nomina FASE 20 (2026-09-10): "No permitir liquidacion
        # definitiva sin fecha de retiro." Antes se podia generar una
        # LIQUIDACION_DEFINITIVA para un empleado que seguia ACTIVO.
        if tipo_liq == "LIQUIDACION_DEFINITIVA":
            empleado_id = request.data.get("empleado_id")
            try:
                empleado_check = (
                    Empleado.objects.filter(id=int(empleado_id))
                    .only("id", "estado", "fecha_retiro")
                    .get()
                )
            except Empleado.DoesNotExist, ValueError, TypeError:
                return Response(
                    {"detail": "empleado_id requerido y valido para LIQUIDACION_DEFINITIVA."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if empleado_check.estado != "RETIRADO" or not empleado_check.fecha_retiro:
                return Response(
                    {
                        "detail": "No se puede generar una liquidacion definitiva para un empleado sin fecha de retiro. "
                        "Retire al empleado primero (PATCH estado=RETIRADO con motivo_retiro y fecha_retiro)."
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

        campos = LiquidacionService.preparar(
            contrato,
            tipo_liq,
            fecha_corte,
            dias_salario_pendiente=dias_salario_pendiente,
            indemnizacion=indemnizacion,
            opciones=LiquidacionFormalService.opciones_desde(request.data),
            causa=str(request.data.get("causa_liquidacion") or "").strip(),
            cargo=str(request.data.get("cargo") or "").strip(),
            elaborado_por=str(request.data.get("elaborado_por") or "").strip(),
            observaciones=observaciones,
            plantilla_uuid=request.data.get("plantilla_uuid") or None,
        )
        # La regla aplicada se guarda como copia aparte (no pasa por el serializer).
        plantilla_uuid = campos.pop("plantilla_uuid", None)
        plantilla_snapshot = campos.pop("plantilla_snapshot", None)
        # Lo calculado manda sobre lo que haya enviado el cliente.
        full_data = dict(request.data)
        full_data.update(campos)

        serializer = LiquidacionPrestacionSerializer(
            data=full_data,
            context=self.get_serializer_context(),
        )
        serializer.is_valid(raise_exception=True)
        serializer.save(
            estado="PROYECTADO",
            plantilla=PlantillaLiquidacion.objects.filter(uuid=plantilla_uuid).first()
            if plantilla_uuid
            else None,
            plantilla_snapshot=plantilla_snapshot,
        )
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @extend_schema(request=None, responses=LiquidacionPrestacionSerializer)
    @action(detail=True, methods=["post"], url_path="marcar-pagado")
    def marcar_pagado(self, request, uuid=None):
        """Registra el pago de la liquidacion (la definitiva salda el prestamo del contrato)."""
        liquidacion = LiquidacionService.marcar_pagado(self.get_object())
        liquidacion = LiquidacionPrestacion.objects.select_related(
            "empleado", "contrato", "plantilla"
        ).get(pk=liquidacion.pk)
        return Response(self.get_serializer(liquidacion).data)

    @action(
        detail=False,
        methods=["post"],
        url_path="generar-lote",
        permission_classes=[IsAdminOrOperadorReadOnly],
    )
    def generar_lote(self, request):
        """
        POST /api/v1/empleados/liquidaciones-prestaciones/generar-lote/
        {tipo_liquidacion: PRIMA_SERVICIOS|CESANTIAS|VACACIONES, fecha_corte, aplicar (bool),
         empleados (lista de uuid, opcional), elaborado_por}
        Liquida el concepto a cada empleado activo segun su contrato. Sin `aplicar` solo simula.
        """
        datos = request.data
        aplicar = str(datos.get("aplicar", "")).lower() in ("1", "true", "on", "si")
        empleados = datos.get("empleados") or None
        if empleados is not None and not isinstance(empleados, list):
            raise DRFValidationError({"empleados": "Debe ser una lista de uuid."})
        resultado = LiquidacionService.generar_lote(
            str(datos.get("tipo_liquidacion") or ""),
            datos.get("fecha_corte"),
            empleados_uuid=empleados,
            aplicar=aplicar,
            elaborado_por=str(datos.get("elaborado_por") or "").strip(),
            plantilla_uuid=datos.get("plantilla_uuid") or None,
        )
        resultado["total"] = str(resultado["total"])
        return Response(resultado, status=status.HTTP_201_CREATED if aplicar else 200)

    # ------------------------------------------------------------------ prima de servicios
    def _contrato_para_prima(self, datos):
        """Contrato ACTIVO del empleado (`empleado_uuid`) o el indicado (`contrato_uuid`)."""
        qs = Contrato.objects.select_related("empleado")
        if str(datos.get("contrato_id") or "").isdigit():
            contrato = qs.filter(pk=int(datos["contrato_id"])).first()
        elif datos.get("contrato_uuid"):
            contrato = qs.filter(uuid=datos["contrato_uuid"]).first()
        elif datos.get("empleado_uuid"):
            contrato = (
                qs.filter(empleado__uuid=datos["empleado_uuid"], estado="ACTIVO")
                .order_by("-fecha_inicio")
                .first()
            )
        else:
            raise DRFValidationError({"empleado_uuid": "Indique el empleado."})
        if contrato is None:
            raise DRFValidationError({"empleado_uuid": "El empleado no tiene un contrato activo."})
        return contrato

    @action(detail=False, methods=["get"], url_path="prima-servicios/contexto")
    def prima_contexto(self, request):
        """GET .../prima-servicios/contexto/?empleado_uuid=... Reglas de la plantilla, semestres y nominas
        por liquidar con las que abre la pantalla «Calcular prima de servicios»."""
        contrato = self._contrato_para_prima(request.query_params)
        return Response(
            PrimaCalculoService.contexto(contrato, request.query_params.get("plantilla_uuid"))
        )

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="prima-servicios/render-offcanvas",
    )
    def prima_render_offcanvas(self, request):
        """GET .../prima-servicios/render-offcanvas/?empleado_uuid=... HTML de la pantalla de la prima."""
        contrato = self._contrato_para_prima(request.query_params)
        return Response(
            {"empleado": contrato.empleado, "ctx": PrimaCalculoService.contexto(contrato)},
            template_name="empleados/offcanvas_prima_servicios.html",
        )

    @action(detail=False, methods=["post"], url_path="prima-servicios/calcular")
    def prima_calcular(self, request):
        """POST .../prima-servicios/calcular/ Calcula SIN guardar (valor, pasos y plantilla usada)."""
        contrato = self._contrato_para_prima(request.data)
        return Response(
            PrimaCalculoService.calcular(contrato, request.data, request.data.get("plantilla_uuid"))
        )

    @action(detail=False, methods=["post"], url_path="prima-servicios/generar")
    def prima_generar(self, request):
        """POST .../prima-servicios/generar/ Guarda la prima y, con `devengo_uuid`, la suma a esa nomina."""
        contrato = self._contrato_para_prima(request.data)
        liquidacion = PrimaCalculoService.generar(
            contrato,
            request.data,
            devengo_uuid=request.data.get("devengo_uuid") or None,
            plantilla_uuid=request.data.get("plantilla_uuid") or None,
        )
        liquidacion = LiquidacionPrestacion.objects.select_related(
            "empleado", "contrato", "plantilla", "devengo"
        ).get(pk=liquidacion.pk)
        return Response(self.get_serializer(liquidacion).data, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=["get"], url_path="disponibles")
    def disponibles(self, request):
        """GET .../disponibles/?contrato_uuid=... (o empleado_uuid) [&devengo_uuid=...]

        Las liquidaciones del colaborador que pueden ir en una nomina: las libres (proyectadas y sin nomina)
        y, con `devengo_uuid`, las que ya van en esa nomina (`enlazada=true`). Es lo que muestra el
        formulario de crear/editar nomina para asociarlas y remitirlas a pago.
        """
        contrato = self._contrato_para_prima(request.query_params)
        filas = list(LiquidacionNominaService.liquidaciones_disponibles(contrato))
        devengo_uuid = request.query_params.get("devengo_uuid")
        if devengo_uuid:
            filas = [
                *LiquidacionPrestacion.objects.filter(
                    contrato=contrato, devengo__uuid=devengo_uuid
                ).order_by("id"),
                *filas,
            ]
        return Response(
            [
                {
                    "uuid": str(liq.uuid),
                    "tipo": liq.tipo_liquidacion,
                    "tipo_display": liq.get_tipo_liquidacion_display(),
                    "fecha_corte": liq.fecha_corte.isoformat() if liq.fecha_corte else None,
                    "valor_total": str(liq.valor_total),
                    "enlazada": bool(liq.devengo_id),
                    "advertencias": _advertencias_liquidacion(liq),
                }
                for liq in filas
            ]
        )

    @action(detail=True, methods=["post"], url_path="agregar-a-nomina")
    def agregar_a_nomina(self, request, uuid=None):
        """POST .../{uuid}/agregar-a-nomina/ {devengo_uuid}: suma la liquidacion a esa nomina por liquidar."""
        liquidacion = self.get_object()
        devengo = Devengo.objects.filter(uuid=request.data.get("devengo_uuid")).first()
        if devengo is None:
            raise DRFValidationError({"devengo_uuid": "Escoja la nómina."})
        LiquidacionNominaService.agregar(liquidacion, devengo)
        liquidacion = LiquidacionPrestacion.objects.select_related(
            "empleado", "contrato", "plantilla", "devengo"
        ).get(pk=liquidacion.pk)
        return Response(self.get_serializer(liquidacion).data)

    @action(detail=True, methods=["post"], url_path="quitar-de-nomina")
    def quitar_de_nomina(self, request, uuid=None):
        """POST .../{uuid}/quitar-de-nomina/: saca la liquidacion de su nomina (mientras siga por liquidar)."""
        liquidacion = self.get_object()
        LiquidacionNominaService.quitar(liquidacion)
        liquidacion = LiquidacionPrestacion.objects.select_related(
            "empleado", "contrato", "plantilla", "devengo"
        ).get(pk=liquidacion.pk)
        return Response(self.get_serializer(liquidacion).data)

    @action(
        detail=False,
        methods=["get"],
        url_path="empleados-con-liquidaciones",
        permission_classes=[IsAdminOrOperadorReadOnly],
    )
    def empleados_con_liquidaciones(self, request):
        """
        GET /api/v1/empleados/liquidaciones-prestaciones/empleados-con-liquidaciones/
        Retorna lista de empleados con su conteo de liquidaciones.
        Empleados con liquidaciones aparecen primero (orden DESC por conteo).
        Soporta ?q=texto para filtrar por nombre o documento.
        """

        from django.db.models import Count, Q

        q = request.query_params.get("q", "").strip()

        qs = (
            Empleado.objects.annotate(
                total_liquidaciones=Count("contratos__liquidaciones", distinct=True)
            )
            .only("id", "uuid", "primer_nombre", "primer_apellido", "numero_documento")
            .order_by("-total_liquidaciones", "primer_apellido", "primer_nombre")
        )

        if q:
            qs = qs.filter(
                Q(primer_nombre__icontains=q)
                | Q(primer_apellido__icontains=q)
                | Q(numero_documento__icontains=q)
            )

        data = [
            {
                "uuid": str(emp.uuid),
                "nombre_completo": f"{emp.primer_nombre} {emp.primer_apellido}".strip(),
                "numero_documento": emp.numero_documento or "",
                "total_liquidaciones": emp.total_liquidaciones,
            }
            for emp in qs
        ]
        return Response(data, status=status.HTTP_200_OK)

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/crear",
        permission_classes=[IsAdminOrOperadorReadOnly],
    )
    def render_offcanvas_crear(self, request):
        """
        GET /api/v1/empleados/liquidaciones-prestaciones/render-offcanvas/crear/
        ?empleado_uuid=<uuid>  — UUID del empleado (AGENTS.md §14)
        """

        context = {"tipos_liquidacion": LiquidacionPrestacion.TIPOS}

        empleado_uuid = request.query_params.get("empleado_uuid") or request.query_params.get(
            "empleado"
        )
        if empleado_uuid:
            try:
                emp = (
                    Empleado.objects.filter(uuid=empleado_uuid)
                    .only("id", "uuid", "primer_nombre", "primer_apellido", "numero_documento")
                    .first()
                )
                if emp:
                    context["empleado"] = emp
                    # v2026-10-06: NO filtrar por estado="ACTIVO" -- retirar a
                    # un empleado (estado=RETIRADO) cancela automaticamente
                    # su contrato activo (EmpleadoViewSet.perform_update(),
                    # estado -> INACTIVO), y LIQUIDACION_DEFINITIVA exige
                    # precisamente que el empleado este RETIRADO
                    # (business_service.py). Filtrar por ACTIVO aqui dejaba
                    # contrato=None para cualquier empleado ya retirado ->
                    # contrato_id vacio en el form -> el boton de guardar
                    # bloqueaba el guardado con "Debe seleccionar un empleado
                    # con contrato activo", sin forma de completar nunca una
                    # liquidacion definitiva real desde esta UI (verificado
                    # con Playwright). create() (mas abajo) tampoco exige
                    # estado="ACTIVO" en el contrato -- solo esta vista lo
                    # hacia. Se toma el contrato mas reciente del empleado.
                    context["contrato"] = (
                        Contrato.objects.filter(empleado_id=emp.id)
                        .only(
                            "id",
                            "uuid",
                            "cargo",
                            "salario_mensual",
                            "auxilio_transporte",
                            "tipo",
                            "fecha_inicio",
                        )
                        .order_by("-fecha_inicio")
                        .first()
                    )
            except Exception:
                pass

        if "empleado" not in context:
            context["empleados_disponibles"] = (
                Empleado.objects.filter(contratos__estado="ACTIVO")
                .distinct()
                .only("id", "uuid", "primer_nombre", "primer_apellido", "numero_documento")
            )

        return Response(context, template_name="empleados/offcanvas_crear_liquidacion.html")

    @action(
        detail=False,
        methods=["get"],
        url_path="simular",
        permission_classes=[IsAdminOrOperadorReadOnly],
    )
    def simular(self, request):
        """
        GET /api/v1/empleados/liquidaciones-prestaciones/simular/
        ?contrato_uuid=<uuid>&fecha_corte=YYYY-MM-DD&tipo_liquidacion=TIPO
        Simula la liquidacion de prestaciones sin guardar en la base de datos.
        Acepta contrato_uuid (preferido, AGENTS.md §14) o contrato_id (legacy).
        """
        contrato_uuid = request.query_params.get("contrato_uuid")
        contrato_id = request.query_params.get("contrato_id")
        fecha_corte = request.query_params.get("fecha_corte")
        tipo_liq = request.query_params.get("tipo_liquidacion", "LIQUIDACION_DEFINITIVA")

        # Nuevos parametros opcionales
        dias_salario_pendiente = request.query_params.get("dias_salario_pendiente", 0)
        indemnizacion = request.query_params.get("indemnizacion", 0)
        motivo_retiro = request.query_params.get("motivo_retiro")

        try:
            dias_salario_pendiente = int(dias_salario_pendiente) if dias_salario_pendiente else 0
        except ValueError, TypeError:
            dias_salario_pendiente = 0

        try:
            indemnizacion = Decimal(str(indemnizacion)) if indemnizacion else Decimal("0.00")
        except ValueError, TypeError:
            indemnizacion = Decimal("0.00")

        if not (contrato_uuid or contrato_id) or not fecha_corte:
            return Response(
                {"error": "contrato_uuid (o contrato_id) y fecha_corte son requeridos"}, status=400
            )

        try:
            qs = Contrato.objects.filter().only(
                "id",
                "uuid",
                "tipo",
                "estado",
                "salario_mensual",
                "auxilio_transporte",
                "fecha_inicio",
                "prestamos_empresa",
            )
            contrato = qs.get(uuid=contrato_uuid) if contrato_uuid else qs.get(id=int(contrato_id))
        except Contrato.DoesNotExist, ValueError, TypeError:
            return Response({"error": "Contrato no encontrado"}, status=404)

        # mision auditoria nomina FASE 21 (2026-09-10): calculo automatico de
        # indemnizacion por causal (CST art. 64) cuando se pasa motivo_retiro.
        indemnizacion_info = None
        if motivo_retiro:
            from django.utils.dateparse import parse_date

            fc = parse_date(fecha_corte) if isinstance(fecha_corte, str) else fecha_corte
            indemnizacion_info = NominaCalculationService.calcular_indemnizacion_despido(
                contrato=contrato,
                fecha_retiro=fc,
                motivo_retiro=motivo_retiro,
            )
            if not request.query_params.get("indemnizacion"):
                indemnizacion = indemnizacion_info["valor"]

        try:
            resultados = NominaCalculationService.calcular_liquidacion_prestaciones(
                contrato=contrato,
                tipo_liquidacion=tipo_liq,
                fecha_corte=fecha_corte,
                dias_salario_pendiente=dias_salario_pendiente,
                indemnizacion=indemnizacion,
                opciones={
                    **LiquidacionFormalService.opciones_desde(request.query_params),
                    **(
                        {"plantilla_uuid": request.query_params["plantilla_uuid"]}
                        if request.query_params.get("plantilla_uuid")
                        else {}
                    ),
                },
            )
            formal = resultados.pop("formal", None)
            plantilla_usada = resultados.pop("plantilla", None)
            if indemnizacion_info:
                resultados["indemnizacion_detalle"] = {
                    k: (str(v) if isinstance(v, Decimal) else v)
                    for k, v in indemnizacion_info.items()
                }
            # Indemnizacion calculada con la plantilla (CST art. 64): se SUGIERE, nunca se suma sola.
            sugerida = None
            if tipo_liq == "LIQUIDACION_DEFINITIVA" and request.query_params.get(
                "sugerir_indemnizacion"
            ):
                from django.utils.dateparse import parse_date

                info = NominaCalculationService.calcular_indemnizacion_despido(
                    contrato=contrato,
                    fecha_retiro=parse_date(fecha_corte),
                    motivo_retiro=request.query_params["sugerir_indemnizacion"],
                )
                sugerida = {k: (str(v) if isinstance(v, Decimal) else v) for k, v in info.items()}

            if tipo_liq == "PRIMA_SERVICIOS":
                dias = resultados["dias_primas"]
                valor = resultados["valor_primas"]
            elif tipo_liq == "CESANTIAS":
                dias = resultados["dias_cesantias"]
                valor = resultados["valor_cesantias"]
            elif tipo_liq == "VACACIONES":
                dias = resultados["dias_vacaciones"]
                valor = resultados["valor_vacaciones"]
            else:
                dias = resultados["dias_cesantias"]
                valor = resultados["total_neto"]

            salario_base_liq = Decimal(str(contrato.salario_mensual)) + Decimal(
                str(contrato.auxilio_transporte)
            )

            response_data = {
                "resultados": {
                    "dias_primas": resultados["dias_primas"],
                    "dias_cesantias": resultados["dias_cesantias"],
                    "dias_intereses": resultados["dias_intereses"],
                    "dias_vacaciones": resultados["dias_vacaciones"],
                    "valor_primas": str(resultados["valor_primas"]),
                    "valor_cesantias": str(resultados["valor_cesantias"]),
                    "valor_intereses": str(resultados["valor_intereses"]),
                    "valor_vacaciones": str(resultados["valor_vacaciones"]),
                    "total_prestaciones": str(resultados["total_prestaciones"]),
                    "dias_salario_pendiente": resultados["dias_salario_pendiente"],
                    "salario_pendiente": str(resultados["salario_pendiente"]),
                    "indemnizacion": str(resultados["indemnizacion"]),
                    "prestamos_deducidos": str(resultados["prestamos_deducidos"]),
                    "total_neto": str(resultados["total_neto"]),
                    "fecha_inicio_contrato": resultados["fecha_inicio_contrato"],
                    "fecha_corte": resultados["fecha_corte"],
                    "fecha_inicio_primas": resultados["fecha_inicio_primas"],
                    "fecha_inicio_cesantias": resultados["fecha_inicio_cesantias"],
                    "fecha_inicio_vacaciones": resultados["fecha_inicio_vacaciones"],
                },
                "dias_base_calculo": dias,
                "base_salarial": str(salario_base_liq),
                "valor_total": str(valor),
                "total_neto": str(resultados["total_neto"]),
                "hoja": (
                    {
                        k: (v.isoformat() if hasattr(v, "isoformat") else str(v))
                        for k, v in formal.items()
                        if k != "pasos"
                    }
                    if formal
                    else None
                ),
                # Desglose formula por formula y regla normativa aplicada (para revisar antes de confirmar).
                "pasos": (formal or {}).get("pasos", []),
                "plantilla": plantilla_usada,
                "indemnizacion_sugerida": sugerida,
                "porcentajes": {
                    "salud_empleado": (formal or {}).get("pct_salud"),
                    "pension_empleado": (formal or {}).get("pct_pension"),
                },
            }
            return Response(response_data, status=200)
        except Exception as e:
            return Response({"error": str(e)}, status=400)

    @action(
        detail=True,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer, JSONRenderer],
        url_path="render-offcanvas/detalle",
        permission_classes=[IsAdminOrOperadorReadOnly],
    )
    def render_offcanvas_detalle(self, request, **kwargs):
        """
        Endpoint HTMX para cargar offcanvas de detalle de liquidacion.
        GET /api/v1/empleados/liquidaciones-prestaciones/<uuid>/render-offcanvas/detalle/
        """
        try:
            liquidacion = self.get_object()
        except Http404, NotFound, ObjectDoesNotExist:
            return Response(
                {"error": "Liquidacion no encontrada"}, status=status.HTTP_404_NOT_FOUND
            )

        context = {
            "liquidacion": liquidacion,
            "empleado": liquidacion.empleado,
            "contrato": liquidacion.contrato,
            "desglose": liquidacion.desglose_conceptos or {},
            # Pago: la nomina donde va (si va en una) o las nominas «por liquidar» donde se puede sumar.
            "devengo": liquidacion.devengo,
            "nominas": (
                LiquidacionNominaService.nominas_disponibles(liquidacion.contrato)
                if liquidacion.estado == "PROYECTADO" and not liquidacion.devengo_id
                else []
            ),
        }
        return Response(context, template_name="empleados/offcanvas_detalle_liquidacion.html")

    @action(
        detail=True,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="pdf",
        permission_classes=[IsAdminOrOperadorReadOnly],
    )
    def pdf(self, request, **kwargs):
        """
        GET /api/v1/empleados/liquidaciones-prestaciones/<uuid>/pdf/
        Renderiza un documento HTML listo para imprimir / guardar como PDF.
        """
        try:
            liquidacion = LiquidacionPrestacion.objects.select_related("empleado", "contrato").get(
                uuid=self.kwargs.get(self.lookup_field)
            )
        except LiquidacionPrestacion.DoesNotExist:
            return Response(
                {"error": "Liquidacion no encontrada"}, status=status.HTTP_404_NOT_FOUND
            )

        if request.query_params.get("formato") == "pdf":
            pdf = LiquidacionPDFService.generar_pdf(liquidacion)
            respuesta = HttpResponse(pdf, content_type="application/pdf")
            nombre = f"Liquidacion {liquidacion.empleado.nombre_completo}.pdf"
            respuesta["Content-Disposition"] = f'attachment; filename="{nombre}"'
            return respuesta
        return Response(
            LiquidacionPDFService.contexto(liquidacion, para_pdf=False),
            template_name="empleados/liquidacion_pdf.html",
        )


class PeriodoNominaViewSet(EliminacionEnCascadaMixin, ServiceErrorMixin, BaseModelViewSet):
    """
    ViewSet para PeriodoNomina (mision nomina 2026-08-21).

    WARNING: permisos por accion (FASE 22 de la mision, tabla de ejemplo):
    VISOR consulta; OPERADOR + consultar/crear/preliquidar/enviar-revision;
    ADMIN + aprobar/marcar-pagado/cerrar/anular/bloquear/desbloquear.
    Se reutiliza HasRole (ya existente) fijando required_roles por
    accion en get_permissions() -- no se crea ninguna clase de permiso nueva.
    """

    queryset = PeriodoNomina.objects.none()
    serializer_class = PeriodoNominaSerializer
    permission_classes = [IsAuthenticated]

    _ROLES_POR_ACCION = {
        "create": ["ADMIN", "OPERADOR"],
        # Sin estas tres, HasRole dejaba editar/borrar periodos a cualquier rol (VISOR incluido).
        "update": ["ADMIN"],
        "partial_update": ["ADMIN"],
        "destroy": ["ADMIN"],
        "preliquidar": ["ADMIN", "OPERADOR"],
        "enviar_a_revision": ["ADMIN", "OPERADOR"],
        "rechazar_revision": ["ADMIN"],
        "aprobar": ["ADMIN"],
        "marcar_pagado": ["ADMIN"],
        "cerrar": ["ADMIN"],
        "anular": ["ADMIN"],
        "bloquear": ["ADMIN"],
        "desbloquear": ["ADMIN"],
    }

    def get_permissions(self):
        # VISOR no ve la nomina (salarios): lo no listado exige ADMIN u OPERADOR.
        self.required_roles = self._ROLES_POR_ACCION.get(self.action, ["ADMIN", "OPERADOR"])
        return [HasRole()]

    def get_queryset(self):
        estado = self.request.query_params.get("estado")
        return PeriodoNominaSelector.get_list(estado=estado)

    @action(detail=False, methods=["post"], url_path="dt")
    def dt(self, request):
        """
        DataTables 3.x server-side (mismo patron ya validado en Ventas/
        Bancos/Facturas/Clientes/Proveedores/Compras/Gastos/Empleados -- ver
        docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md). Reemplaza
        PeriodoNominaTable/PeriodoNominaTableView (django-tables2,
        retirados). base_qs reutiliza get_queryset() (mismo selector
        anotado -- empleados_count/total_neto_periodo -- que ya usa "list").
        """
        base_qs = self.get_queryset()

        # PLAN_REDISENO_UX_NOMINA (F3): columna "Pendientes" nueva en indice
        # 4 (tabla_periodos.html/periodo_list.js) -- desplaza Total Neto/
        # Estado/Acciones un indice.
        spec = DataTableSpec(
            fields_map={
                0: "periodo_mes",
                2: "fecha_pago",
                6: "estado",
            },
            search_fields=["periodo_mes"],
            base_qs=base_qs,
            serializer=PeriodoNominaSerializer,
            column_filters={
                0: ColumnFilter("periodo_mes", ColumnFilterType.ICONTAINS),
                2: ColumnFilter("fecha_pago", ColumnFilterType.DATE_RANGE),
                6: ColumnFilter("estado", ColumnFilterType.EXACT),
            },
        )
        return DataTableServer(spec).handle(request)

    def perform_update(self, serializer):
        """Aprobado/pagado/cerrado/anulado/bloqueado solo admite notas (observaciones):
        fechas y mes ya sirvieron de base a nominas aprobadas o pagadas."""
        periodo = serializer.instance
        if periodo.estado not in {"ABIERTO", "PRELIQUIDADO"}:
            if set(serializer.validated_data) - {"observaciones"}:
                raise DRFValidationError(
                    {
                        "estado": f'El periodo esta "{periodo.get_estado_display()}": '
                        "solo se pueden editar las observaciones."
                    }
                )
        super().perform_update(serializer)

    def perform_create(self, serializer):
        perfil = PerfilCRUDService.perfil_de(self.request.user)
        periodo = PeriodoNominaBusinessService.crear_periodo(
            data=serializer.validated_data,
            creado_por=perfil,
        )
        serializer.instance = periodo

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/crear",
        permission_classes=[IsAuthenticated],
    )
    def render_offcanvas_crear(self, request):
        """GET /api/v1/empleados/periodos-nomina/render-offcanvas/crear/"""
        return Response({}, template_name="empleados/offcanvas_crear_periodo.html")

    def objeto_a_eliminar(self):
        return self._get_periodo_or_404()

    def _get_periodo_or_404(self):
        try:
            return PeriodoNominaSelector.get_detail(self.kwargs.get(self.lookup_field))
        except PeriodoNomina.DoesNotExist:
            raise NotFound("Periodo de nomina no encontrado.") from None

    @action(detail=True, methods=["get"])
    def resumen(self, request, **kwargs):
        """GET /periodos-nomina/<uuid>/resumen/ -- FASE 9: pantalla de revision."""
        periodo = self._get_periodo_or_404()
        data = PeriodoNominaSelector.get_resumen(periodo.id)
        data["periodo"] = PeriodoNominaSerializer(
            periodo, context=self.get_serializer_context()
        ).data
        return Response(data)

    @action(detail=True, methods=["post"])
    def preliquidar(self, request, **kwargs):
        periodo = self._get_periodo_or_404()
        resultado = PeriodoNominaBusinessService.preliquidar_periodo(periodo)
        return Response(resultado, status=status.HTTP_200_OK)

    @action(detail=True, methods=["get"], url_path="empleados-pendientes")
    def empleados_pendientes(self, request, **kwargs):
        """
        GET /periodos-nomina/<uuid>/empleados-pendientes/?search=... (mision
        auditoria nomina, correccion arquitectonica 2026-09-10, FASE 9-11):
        unica fuente de verdad de "a quien le falta liquidar" en ESTE periodo
        -- el frontend NUNCA calcula esto localmente. Solo datos humanos
        (nombre/documento/cargo/tipo contrato/fecha ingreso), no exponer
        IDs tecnicos como dato principal.

        `search` (PLAN_REDISENO_UX_NOMINA, F2): mismo patron ya usado en
        `DevengoViewSet.empleados_con_nominas()` (filtrado server-side, sin
        paginacion DRF -- el universo de elegibles por periodo es acotado).
        """
        periodo = self._get_periodo_or_404()
        search = request.query_params.get("search", "").strip() or None
        pendientes = EmpleadoSelector.get_empleados_pendientes_para_periodo(periodo, search=search)
        data = [
            {
                "uuid": str(e.uuid),
                "nombre_completo": e.nombre_completo,
                "numero_documento": e.numero_documento,
                "cargo": getattr(e, "contrato_cargo", "") or "",
                "contrato_tipo": getattr(e, "contrato_tipo", "") or "",
                "contrato_uuid": str(getattr(e, "contrato_uuid", "") or ""),
                "fecha_ingreso": e.fecha_ingreso.isoformat() if e.fecha_ingreso else None,
            }
            for e in pendientes
        ]
        return Response(data)

    @action(detail=True, methods=["get"], url_path="empleados-liquidados")
    def empleados_liquidados(self, request, **kwargs):
        """
        GET /periodos-nomina/<uuid>/empleados-liquidados/ (FASE 17): empleados
        con Devengo (no anulado) YA vinculado a este periodo -- cada uno con
        SUS PROPIOS dias_laborados/totales, nunca forzados a coincidir entre si.
        """
        periodo = self._get_periodo_or_404()
        devengos = DevengoSelector.get_by_periodo(periodo.id)
        data = [
            {
                "uuid": str(d.uuid),
                "empleado_uuid": str(d.empleado.uuid),
                "empleado_nombre": d.empleado.nombre_completo,
                "empleado_documento": d.empleado.numero_documento,
                "dias_laborados": str(d.dias_laborados),
                "total_devengado": str(
                    d.salario_base + d.auxilio_transporte + d.otros_devengos + d.valor_horas_extras
                ),
                "total_deducciones": str(
                    d.salud_empleado + d.pension_empleado + d.prestamos + d.descuentos_operativos
                ),
                "neto_pagar": str(d.neto_pagar),
            }
            for d in devengos
        ]
        return Response(data)

    @action(detail=True, methods=["post"], url_path="enviar-revision")
    def enviar_a_revision(self, request, **kwargs):
        """LOOP 8 (PLAN_MARCO_APROBACIONES_EMPRESARIAL_SINTEL_LOOP.md): crea
        la SolicitudAprobacion real al entrar a EN_REVISION (ver
        PeriodoNominaBusinessService.enviar_a_revision())."""
        periodo = self._get_periodo_or_404()
        perfil = PerfilCRUDService.perfil_de(request.user)
        from apps.approvals.models import SolicitudAprobacion

        periodo = PeriodoNominaBusinessService.enviar_a_revision(periodo, usuario=perfil)
        advertencias = aplicar_politica_de_aprobacion(
            SolicitudAprobacion.TipoDocumento.PAGO_NOMINA, periodo.uuid, perfil
        )
        periodo.refresh_from_db()
        data = PeriodoNominaSerializer(periodo, context=self.get_serializer_context()).data
        if advertencias:
            data["advertencias"] = advertencias
        return Response(data)

    @action(detail=True, methods=["post"], url_path="rechazar-revision")
    def rechazar_revision(self, request, **kwargs):
        periodo = self._get_periodo_or_404()
        perfil = PerfilCRUDService.perfil_de(request.user)
        observacion = request.data.get("observacion", "") if hasattr(request, "data") else ""
        periodo = PeriodoNominaBusinessService.rechazar_revision(
            periodo, usuario=perfil, observacion=observacion
        )
        return Response(
            PeriodoNominaSerializer(periodo, context=self.get_serializer_context()).data
        )

    @action(detail=True, methods=["post"])
    def aprobar(self, request, **kwargs):
        """CORRECCION LOOP 8 (PLAN_MARCO_APROBACIONES_EMPRESARIAL_SINTEL_
        LOOP.md): ya NO aprueba directo -- debe pasar por el Centro de
        Aprobaciones del Dashboard (requiere autorizacion de administrador
        vigente via SolicitudAprobacion). Mismo criterio que
        OrdenCompraBusinessService.cambiar_estado_orden_compra()."""
        return Response(
            {
                "error": "requiere_centro_aprobaciones",
                "message": (
                    "Los periodos de nómina se aprueban desde el Centro de "
                    "Aprobaciones del Dashboard (requiere autorización del "
                    "administrador), no directamente desde Nómina."
                ),
            },
            status=status.HTTP_403_FORBIDDEN,
        )

    @action(detail=True, methods=["post"], url_path="marcar-pagado")
    def marcar_pagado(self, request, **kwargs):
        periodo = self._get_periodo_or_404()
        perfil = PerfilCRUDService.perfil_de(request.user)
        fecha_pago_real = request.data.get("fecha_pago_real")
        periodo = PeriodoNominaBusinessService.marcar_pagado(
            periodo, pagado_por=perfil, fecha_pago_real=fecha_pago_real
        )
        return Response(
            PeriodoNominaSerializer(periodo, context=self.get_serializer_context()).data
        )

    @action(detail=True, methods=["post"])
    def cerrar(self, request, **kwargs):
        periodo = self._get_periodo_or_404()
        periodo = PeriodoNominaBusinessService.cerrar_periodo(periodo)
        return Response(
            PeriodoNominaSerializer(periodo, context=self.get_serializer_context()).data
        )

    @action(detail=True, methods=["post"])
    def anular(self, request, **kwargs):
        periodo = self._get_periodo_or_404()
        periodo = PeriodoNominaBusinessService.anular_periodo(periodo)
        return Response(
            PeriodoNominaSerializer(periodo, context=self.get_serializer_context()).data
        )

    @action(detail=True, methods=["post"])
    def bloquear(self, request, **kwargs):
        periodo = self._get_periodo_or_404()
        periodo = PeriodoNominaBusinessService.bloquear_periodo(periodo)
        return Response(
            PeriodoNominaSerializer(periodo, context=self.get_serializer_context()).data
        )

    @action(detail=True, methods=["post"])
    def desbloquear(self, request, **kwargs):
        periodo = self._get_periodo_or_404()
        estado_destino = request.data.get("estado_destino")
        periodo = PeriodoNominaBusinessService.desbloquear_periodo(periodo, estado_destino)
        return Response(
            PeriodoNominaSerializer(periodo, context=self.get_serializer_context()).data
        )
