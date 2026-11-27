"""
ViewSets DRF para gastos (JSON-only).

v2.62.0: ARQUITECTURA ESTABILIZADA.
- Documento Soporte y Resolucion DIAN con flexibilidad operativa.
- Deprecacion formal de endpoints legacy (410 Gone).
- Integracion con TabulatorFactory y UIManager.
"""

import logging
from decimal import Decimal

from django.shortcuts import get_object_or_404
from django_filters.rest_framework import DjangoFilterBackend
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
from apps.gastos.models import DocumentoSoporte, ResolucionDIAN
from apps.gastos.services import (
    GastoBusinessService,
    GastoServiceMixin,
    ResolucionBusinessService,
    ResolucionServiceMixin,
)
from apps.gastos.services.selectors import DocumentoSelector
from apps.perfil.services.crud_service import PerfilCRUDService

from .import_mixin import GastoImportMixin
from .serializers import (
    GastoDetailSerializer,
    GastoEntradaSerializer,
    GastoSerializer,
    ResolucionDIANCreateSerializer,
    ResolucionDIANDetailSerializer,
    ResolucionDIANListSerializer,
    ResolucionDIANNestedSerializer,
)

logger = logging.getLogger(__name__)


class GastoViewSet(
    FechaEnEjercicioMixin, GastoImportMixin, GastoServiceMixin, ServiceErrorMixin, BaseModelViewSet
):
    """
    ViewSet para gastos (v2.62.0).

    get_queryset() delega en get_qs_list()/get_qs_detail(): el selector
    aplica sus propios .only().
    """

    campo_fecha_ejercicio = "fecha"

    queryset = DocumentoSoporte.objects.none()
    serializer_class = GastoDetailSerializer
    service_class = GastoBusinessService
    http_method_names = ["get", "post", "put", "patch", "delete", "head", "options"]

    pagination_class = StandardResultsSetPagination
    parser_classes = [JSONParser, FormParser, MultiPartParser]
    permission_classes = [
        IsOperadorOrAdminOrReadOnly
    ]  # OPERADOR crea y anula gastos (decision 2026-10-24)
    renderer_classes = [JSONRenderer]

    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ["categoria_contable", "proveedor__numero_documento"]
    search_fields = ["descripcion", "proveedor__razon_social", "consecutivo"]
    ordering_fields = ["fecha", "total", "created_at"]
    ordering = ["-fecha", "-created_at"]

    def get_queryset(self):
        """SSoT: delegar en el selector via el service mixin."""
        if not hasattr(self, "action") or self.action is None:
            return DocumentoSoporte.objects.none()

        if self.action == "list":
            return self.get_qs_list()

        return self.get_qs_detail()

    @action(detail=False, methods=["post"], url_path="dt")
    def dt(self, request):
        """
        DataTables 3.x server-side (mismo patron ya validado en Ventas/
        Bancos/Facturas/Clientes/Proveedores/Compras -- ver
        docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md). Reemplaza
        DocumentoSoporteTable/DocumentoSoporteTableView (django-tables2,
        retirados). "Resoluciones DIAN" tambien migrada, ver
        ResolucionDIANViewSet.dt() mas abajo. base_qs reutiliza
        get_qs_list() (mismo queryset que "list").
        """
        base_qs = self.get_qs_list()

        spec = DataTableSpec(
            fields_map={
                0: "numero_documento_proveedor",
                1: "fecha",
                2: "proveedor__razon_social",
                3: "categoria_contable",
                4: "total",
            },
            search_fields=["descripcion", "proveedor__razon_social", "consecutivo"],
            base_qs=base_qs,
            serializer=GastoSerializer,
            column_filters={
                0: ColumnFilter("numero_documento_proveedor", ColumnFilterType.ICONTAINS),
                1: ColumnFilter("fecha", ColumnFilterType.DATE_RANGE),
                2: ColumnFilter("proveedor__razon_social", ColumnFilterType.ICONTAINS),
                3: ColumnFilter("categoria_contable", ColumnFilterType.EXACT),
                4: ColumnFilter("total", ColumnFilterType.NUMBER_RANGE),
                5: ColumnFilter("anulado", ColumnFilterType.EXACT),
            },
        )
        return DataTableServer(spec).handle(request)

    def get_serializer_class(self):
        if self.action == "list":
            return GastoSerializer
        return GastoDetailSerializer

    def perform_update(self, serializer):
        """
        REM P0-02 (docs/remediation/REM-P0-02.md): PeriodoContable.__doc__
        afirma que edicion de Gastos en periodos cerrados esta bloqueada,
        pero el PATCH por defecto (DRF UpdateModelMixin, sin hook propio)
        nunca lo verificaba. Se bloquea si la fecha actual del documento, o
        la nueva fecha si se esta editando, cae en un periodo CERRADO.
        """
        from rest_framework.exceptions import ValidationError as DRFValidationError

        from apps.contabilidad.services.selectors import verificar_periodo_cerrado

        instance = serializer.instance
        if instance.anulado:
            raise DRFValidationError(
                {"anulado": "No se puede editar un gasto anulado (es un documento sin efecto)."}
            )
        nueva_fecha = serializer.validated_data.get("fecha", instance.fecha)

        for fecha_a_validar in {instance.fecha, nueva_fecha}:
            cerrado, periodo_nombre = verificar_periodo_cerrado(fecha_a_validar)
            if cerrado:
                raise DRFValidationError(
                    {
                        "detail": (
                            f"No se puede editar este documento: la fecha "
                            f"{fecha_a_validar} pertenece al periodo contable "
                            f"'{periodo_nombre}', que ya esta CERRADO."
                        )
                    }
                )

        # Un gasto ya contabilizado: la cuenta del asiento sale de la categoria contable, asi que
        # cambiarla dejaria el asiento inconsistente con el documento (primero se elimina el asiento).
        nueva_categoria = serializer.validated_data.get(
            "categoria_contable", instance.categoria_contable
        )
        if nueva_categoria != instance.categoria_contable:
            from apps.contabilidad.models import AsientoContable

            if AsientoContable.objects.filter(
                documento_origen_app="gastos",
                documento_origen_modelo="DocumentoSoporte",
                documento_origen_id=instance.id,
            ).exists():
                raise DRFValidationError(
                    {
                        "categoria_contable": "El gasto ya fue contabilizado: no se puede "
                        "cambiar su categoria contable. Elimine el asiento en Contabilidad."
                    }
                )

        # Gobernanza: el gasto edita bajo las reglas con las que se creo (o las de su tipo nuevo).
        from apps.gastos.services.plantilla_service import GobernanzaGasto

        GobernanzaGasto.validar_edicion(instance, dict(serializer.validated_data))
        nueva_plantilla = getattr(instance, "_plantilla_nueva", None)
        if nueva_plantilla:
            (
                serializer.validated_data["plantilla"],
                serializer.validated_data["plantilla_snapshot"],
            ) = nueva_plantilla

        # GASTOS_PROYECTOS_01: capturar proyecto anterior antes de guardar --
        # el PATCH de Gasto no pasa por business_service, asi que el
        # recalculo se dispara aqui tras persistir (cubre: cambio de
        # proyecto, desvinculacion, vinculacion posterior, y edicion del
        # subtotal de un gasto ya asociado).
        proyecto_anterior = instance.proyecto_uuid

        super().perform_update(serializer)

        from apps.gastos.services.business_service import _recalcular_proyecto

        proyecto_nuevo = serializer.instance.proyecto_uuid
        proyectos_a_recalcular = {p for p in (proyecto_anterior, proyecto_nuevo) if p}
        for proyecto_uuid in proyectos_a_recalcular:
            _recalcular_proyecto(proyecto_uuid)

    @extend_schema(request=GastoEntradaSerializer, responses={201: GastoDetailSerializer})
    def create(self, request, *args, **kwargs):
        """Crea un nuevo Gasto via Service Layer."""
        try:
            # WARNING: [SEC-M6] Solo nombres de campo, no valores (datos de proveedor/monto).
            _campos = (
                list(request.data.keys())
                if hasattr(request.data, "keys")
                else type(request.data).__name__
            )
            logger.info(f"[GastoViewSet:create] Campos recibidos: {_campos}")

            success, result, status_code = self.service_crear_gasto(request.data.copy())
            if not success:
                logger.warning(f"[GastoViewSet:create] Fallo creacion: {result}")
                return Response(result, status=status_code)

            serializer = self.get_serializer(result)
            return Response(serializer.data, status=status.HTTP_201_CREATED)
        except Exception as e:
            # Auditoria gastos #1: el detalle va al log, no al cliente (mapeo central de errores).
            logger.error(f"Error en GastoViewSet.create: {e}", exc_info=True)
            return self.handle_service_error(e)

    def get_permissions(self):
        # Eliminar fisicamente un gasto es destructivo: solo ADMIN (crear y anular: tambien OPERADOR).
        if self.action == "destroy":
            return [IsAdminOrReadOnly()]
        return super().get_permissions()

    def destroy(self, request, *args, **kwargs):
        """
        Elimina un gasto fisicamente.

        REM P1-02 (docs/remediation/REM-P1-02.md): antes de esta correccion,
        el guard "debe estar anulado antes de eliminar" se saltaba por
        completo cuando settings.DEBUG=True -- la integridad del dato no
        debe depender de una variable de entorno. Corregido: el guard aplica
        siempre, en DEBUG y en produccion por igual.
        """
        try:
            instance = self.get_object()
            if not instance.anulado:
                return Response(
                    {"detail": "El gasto debe estar anulado antes de eliminar."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            success, result, status_code = self.service_class.eliminar_gasto(instance.id)
            return Response(result, status=status_code)
        except Exception as e:
            return self.handle_service_error(e)

    @action(detail=True, methods=["post"], url_path="anular")
    def anular(self, request, uuid=None):
        """Anula un gasto (DocumentoSoporte) v2.62.0."""
        try:
            gasto = self.get_object()
            motivo = request.data.get("motivo")
            if not motivo:
                return Response(
                    {"detail": "Debe especificar un motivo de anulacion."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            usuario_perfil = PerfilCRUDService.perfil_de(request.user)
            if not usuario_perfil:
                return Response(
                    {"detail": "Perfil operativo no encontrado."}, status=status.HTTP_403_FORBIDDEN
                )

            success, result, status_code = self.service_anular_gasto(gasto, motivo, usuario_perfil)
            return Response(result, status=status_code)
        except Exception as e:
            return self.handle_service_error(e)

    @action(detail=False, methods=["get"], url_path="summary")
    def summary(self, request):
        """Obtiene resumen financiero neto."""
        try:
            summary_data = self.service_get_summary()
            return Response(summary_data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    # --- Acciones de Renderizado (UI/HTMX) ---

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/importar",
    )
    def render_offcanvas_importar(self, request):
        """Renderiza el wizard de importación masiva (Excel/CSV) -- no
        necesita contexto de DB, el wizard corre via AJAX propio
        (gasto_import.js)."""
        return Response({}, template_name="gastos/offcanvas_importar_gastos.html")

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/crear",
    )
    def render_offcanvas_crear(self, request):
        """Renderiza offcanvas para crear."""
        import datetime

        resolucion_activa = ResolucionDIAN.objects.filter(vigente=True).first()

        doc_soporte_siguiente = ""
        fecha_default = datetime.date.today().isoformat()
        if resolucion_activa:
            preview = DocumentoSelector.get_siguiente_numero_preview(resolucion_activa)
            doc_soporte_siguiente = preview["formateado"]
            if (
                resolucion_activa.fecha_inicio
                and resolucion_activa.fecha_inicio > datetime.date.today()
            ):
                fecha_default = resolucion_activa.fecha_inicio.isoformat()

        context = {
            "offcanvas_id": "offcanvas-gasto-crear",
            "mode": "create",
            "resolucion_activa": resolucion_activa,
            "doc_soporte_siguiente": doc_soporte_siguiente,
            "fecha_default": fecha_default,
        }
        return Response(context, template_name="gastos/offcanvas_crear_gasto.html")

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

        instance = get_object_or_404(DocumentoSelector.get_detail(), uuid=uuid_val)

        # Pull Model (ADR-001 / §28): retenciones viven en tabla Retencion, no en campos deprecated
        retenciones_fracciones = {}
        try:
            from apps.contabilidad.services.retenciones_service import RetencionesService

            _zero_keys = {"0.00", "0", "0.0"}
            _choices_map = {}
            for fraction_str, _ in (
                DocumentoSoporte.RETEFUENTE_CHOICES + DocumentoSoporte.RETEICA_CHOICES
            ):
                if fraction_str not in _zero_keys:
                    pct_norm = (Decimal(fraction_str) * Decimal("100")).normalize()
                    _choices_map[pct_norm] = fraction_str
            for r in RetencionesService.listar_retenciones_por_documento(
                documento_origen_app="gastos",
                documento_origen_modelo="DocumentoSoporte",
                documento_origen_id=instance.id,
            ):
                if r.tipo in ("RETEFUENTE", "RETEICA", "RETEIVA"):
                    pct_norm = Decimal(str(r.porcentaje)).normalize()
                    retenciones_fracciones[r.tipo] = _choices_map.get(pct_norm, "0.00")
        except Exception as e:
            logger.warning(
                "[GastoViewSet:render_offcanvas_editar] No se pudieron cargar retenciones "
                "para documento id=%s: %s",
                instance.id,
                e,
            )

        context = {
            "instance": instance,
            "offcanvas_id": "offcanvas-gasto-editar",
            "mode": "edit",
            "retenciones_fracciones": retenciones_fracciones,
        }
        return Response(context, template_name="gastos/offcanvas_editar_gasto.html")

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

        instance = get_object_or_404(DocumentoSelector.get_detail(), uuid=uuid_val)
        return Response(
            {"instance": instance, "offcanvas_id": "offcanvas-gasto-detalle"},
            template_name="gastos/offcanvas_detalle_gasto.html",
        )

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/resolucion",
    )
    def render_offcanvas_resolucion(self, request):
        """Renderiza offcanvas de resolucion DIAN."""
        uuid_val = request.query_params.get("uuid") or request.query_params.get("id")
        context = {"offcanvas_id": "offcanvas-resolucion-editor"}

        if uuid_val:
            instance = get_object_or_404(ResolucionDIAN, uuid=uuid_val)
            context["instance"] = instance
            context["mode"] = "edit"
        else:
            context["mode"] = "create"

        return Response(context, template_name="gastos/offcanvas_resolucion.html")


class ResolucionDIANViewSet(ResolucionServiceMixin, ServiceErrorMixin, BaseModelViewSet):
    """
    ViewSet para Resoluciones DIAN (v2.62.0).
    """

    queryset = ResolucionDIAN.objects.none()
    serializer_class = ResolucionDIANDetailSerializer
    service_class = ResolucionBusinessService
    pagination_class = StandardResultsSetPagination
    http_method_names = ["get", "post", "put", "patch", "delete", "head", "options"]

    permission_classes = [IsAdminOrReadOnly]
    parser_classes = [JSONParser, FormParser, MultiPartParser]
    renderer_classes = [JSONRenderer]

    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["numero_resolucion", "prefijo"]
    ordering_fields = ["fecha_resolucion", "vigente", "created_at"]
    ordering = ["-vigente", "-fecha_resolucion"]

    def get_queryset(self):
        if not hasattr(self, "action") or self.action is None:
            return ResolucionDIAN.objects.none()
        if self.action == "list":
            return self.get_qs_list()
        return self.get_qs_detail()

    @action(detail=False, methods=["post"], url_path="dt")
    def dt(self, request):
        """
        DataTables 3.x server-side (mismo patron ya validado en Ventas/
        Bancos/Facturas/Clientes/Proveedores/Compras/Gastos -- ver
        docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md). Reemplaza
        ResolucionDIANTable/ResolucionDIANTableView (django-tables2,
        retirados). base_qs reutiliza get_qs_list() (mismo queryset que
        "list").
        """
        base_qs = self.get_qs_list()

        spec = DataTableSpec(
            fields_map={
                0: "numero_resolucion",
                2: "fecha_fin",
                3: "vigente",
            },
            search_fields=["numero_resolucion", "prefijo"],
            base_qs=base_qs,
            serializer=ResolucionDIANListSerializer,
            column_filters={
                0: ColumnFilter("numero_resolucion", ColumnFilterType.ICONTAINS),
                2: ColumnFilter("fecha_fin", ColumnFilterType.DATE_RANGE),
                3: ColumnFilter("vigente", ColumnFilterType.EXACT),
            },
        )
        return DataTableServer(spec).handle(request)

    def get_serializer_class(self):
        if self.action == "list":
            return ResolucionDIANListSerializer
        if self.action in ("create", "update", "partial_update"):
            return ResolucionDIANCreateSerializer
        return ResolucionDIANDetailSerializer

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            resultado = self.service_crear_resolucion(serializer)
            return Response(
                ResolucionDIANDetailSerializer(resultado).data, status=status.HTTP_201_CREATED
            )
        except Exception as e:
            return self.handle_service_error(e)

    def update(self, request, *args, **kwargs):
        """PUT/PATCH: antes respondian 200 sin guardar nada (el serializer de detalle es solo
        lectura) aunque el formulario de la UI edita con PUT."""
        partial = kwargs.pop("partial", False)
        instance = self.get_object()
        serializer = self.get_serializer(instance, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        try:
            resultado = self.service_actualizar_resolucion(instance, serializer)
            return Response(
                ResolucionDIANDetailSerializer(resultado).data, status=status.HTTP_200_OK
            )
        except Exception as e:
            return self.handle_service_error(e)

    @action(detail=True, methods=["post"], url_path="desactivar")
    def desactivar(self, request, uuid=None):
        try:
            resolucion = self.get_object()
            resultado = self.service_desactivar_resolucion(resolucion)
            return Response(self.get_serializer(resultado).data, status=status.HTTP_200_OK)
        except Exception as e:
            return self.handle_service_error(e)

    @action(detail=False, methods=["get"], url_path="activa")
    def activa(self, request):
        try:
            resolucion = self.service_obtener_vigente()
            if not resolucion:
                return Response(
                    {"error": "No hay resolucion vigente."}, status=status.HTTP_404_NOT_FOUND
                )
            return Response(
                ResolucionDIANNestedSerializer(resolucion).data, status=status.HTTP_200_OK
            )
        except Exception as e:
            return self.handle_service_error(e)
