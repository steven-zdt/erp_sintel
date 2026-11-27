"""
ViewSets para la app facturas.

# WARNING: v2.30: API-First (DRF JSON-only) - Solo endpoints REST.
- Service Layer: Toda la lógica de negocio está en services.py
- SessionAuthentication: Habilitado para consumo desde workspace (cookies de sesión)

Referencia: https://www.django-rest-framework.org/api-guide/viewsets/
"""

import logging
import uuid as uuid_module
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError, Q

# # WARNING: DEPRECATED v2.40: DataTableSpec y DataTableServer eliminados - usar StandardResultsSetPagination
from django.http import Http404, HttpResponse
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.filters import OrderingFilter, SearchFilter
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.renderers import JSONRenderer
from rest_framework.request import Request
from rest_framework.response import Response

from apps.core.api.base import BaseModelViewSet
from apps.core.api.pagination import StandardResultsSetPagination
from apps.core.api.permissions import IsAdminOrReadOnly
from apps.core.api.renderers import SafeTemplateHTMLRenderer
from apps.core.datatable import ColumnFilter, ColumnFilterType, DataTableServer, DataTableSpec
from apps.core.ejercicios import pagos_no_gestionados_activo
from apps.facturas.api.mixins import (
    FacturaImportListMixin,
    FacturaUBLMixin,
    FacturaXMLMixin,
)
from apps.facturas.models import Factura, ItemFactura, NotaCredito
from apps.facturas.services import (
    FacturaBusinessService,
    FacturaCRUDService,
    FacturaSelectors,
    FacturaServiceMixin,
)
from apps.facturas.services.electronic_invoice_service import (
    ElectronicInvoiceApplicationService,
)
from apps.facturas.services.plantilla_service import GobernanzaFactura

from .serializers import (
    ConfirmarModalidadIvaSerializer,
    FacturaDetailSerializer,
    FacturaListSerializer,
    FacturaWriteSerializer,
    ItemFacturaSerializer,
    NotaCreditoDetailSerializer,
    NotaCreditoListSerializer,
)

logger = logging.getLogger(__name__)

# Logger normalizado para facturas (upload, import, etc.)
log_up = logging.getLogger("facturas")

# Claves estándar de LogRecord que NO se pueden pisar
_RESERVED = {
    "name",
    "msg",
    "args",
    "levelname",
    "levelno",
    "pathname",
    "filename",
    "module",
    "exc_info",
    "exc_text",
    "stack_info",
    "lineno",
    "funcName",
    "created",
    "msecs",
    "relativeCreated",
    "thread",
    "threadName",
    "processName",
    "process",
    "asctime",
    "message",
}


def safe_extra(d: dict) -> dict:
    """
    Devuelve un nuevo dict sin colisión con LogRecord; renombra claves reservadas añadiendo sufijo '_x'.

    # WARNING: FORÉNSICA: Evita KeyError "Attempt to overwrite ..." cuando una clave en 'extra'
    colisiona con atributos estándar de LogRecord.
    """
    if not d:
        return {}
    out = {}
    for k, v in d.items():
        out[k + "_x" if k in _RESERVED else k] = v
    return out


def mini_error(message: str, code: str, status_code: int) -> Response:
    """
    Helper minimalista para respuestas de error.

    Formato: {"error": code, "message": message}
    """
    return Response({"error": code, "message": message}, status=status_code)


class FacturaViewSet(
    FacturaUBLMixin,
    FacturaXMLMixin,
    FacturaImportListMixin,
    FacturaServiceMixin,
    BaseModelViewSet,
):
    """
    FACTURAS MODULE — CONTROL CONTABLE

    # WARNING: REGLAS DE NEGOCIO v2.95:
    Las facturas son documentos históricos importados desde sistemas externos.
    - [OK] ELIMINACIÓN: Se habilita la eliminación directa sin restricciones.
    - [OK] La factura puede eliminarse incluso si tiene notas de crédito asociadas.
    - [OK] No hay validaciones que bloqueen la eliminación por vínculos contables o documentos relacionados.
    - # WARNING: EDICIÓN: NUNCA se pueden editar, actualizar o modificar (inmutabilidad solo para edición).
    - Las correcciones fiscales se realizan mediante Notas Crédito/Débito.

    Endpoints permitidos:
    - GET /facturas/ → Lista de facturas (paginada)
    - GET /facturas/{id}/ → Detalle de factura (read-only)
    - GET /facturas/{id}/xml/ → XML de factura (auditoría)
    - POST /facturas/upload-ubl/ → Importar factura desde XML UBL (único POST permitido)
    - DELETE /facturas/{id}/ → Eliminar factura (sin restricciones)
    - PATCH /facturas/{id}/ → Edición limitada: fecha_vencimiento, estado, retenciones, formas de pago (v2.95)

    Endpoints bloqueados:
    - POST /facturas/ → 405 Method Not Allowed (solo importación vía upload-ubl)
    - PUT /facturas/{id}/ → 405 Method Not Allowed (uso PATCH en su lugar)

    # WARNING: OPTIMIZACIÓN: NO usa .all(), usa only() para reducir SELECT.
    [OK] Escalable (millones de facturas)
    [OK] Perfecto para supervisión contable
    """

    """
    # WARNING: v2.40: ViewSet para Facturas con Tabulator Factory.
    Usa StandardResultsSetPagination para paginación remota.
    """
    permission_classes = [IsAdminOrReadOnly]
    pagination_class = StandardResultsSetPagination
    parser_classes = [
        JSONParser,
        FormParser,
        MultiPartParser,
    ]  # # WARNING: v2.40: JSON (principal) + FormParser (legacy) + MultiPartParser (upload)
    renderer_classes = [JSONRenderer]  # # WARNING: v2.40: Solo JSON (no BrowsableAPIRenderer)

    # # WARNING: v2.95: EDICIÓN LIMITADA - PATCH permite cambios en campos específicos (vencimiento, estado, retenciones, formas de pago)
    # GET, DELETE y POST (solo upload-ubl) permitidos. PATCH permitido con restricciones en allowed_fields
    http_method_names = ["get", "head", "options", "post", "patch", "delete"]

    # # WARNING: NO usar queryset = Factura.objects.all()
    # Se define en get_queryset() con only() para optimización

    # Filtros y búsqueda
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_fields = {
        "estado": ["exact"],
        "estado_pago": ["exact"],
        "naturaleza": ["exact"],
        "origen": ["exact"],  # Facturas Hub FASE 26
        "source_system": ["exact"],  # Facturas Hub FASE 26
        "fecha_emision": ["date__gte", "date__lte", "date", "gte", "lte", "exact"],
        "cliente_uuid": ["exact"],
        "proveedor_uuid": ["exact"],
        "modalidad_iva": ["exact"],  # IVA AIU: NORMAL / AIU / REVISAR (bandeja «Revisar IVA AIU»)
    }
    search_fields = ["numero", "cufe", "receptor_razon_social", "emisor_razon_social"]
    ordering_fields = ["fecha_emision", "consecutivo", "total"]
    ordering = ["-fecha_emision", "-consecutivo"]

    def get_queryset(self):
        """
        QuerySet optimizado usando qs_list() y qs_detail() del service.

        # WARNING: v2.40: Alineado con Service Layer Pattern y Tabulator Factory.
        - LIST: usa qs_list() (LIST_FIELDS) con soporte ?search=
        - RETRIEVE: usa qs_detail() (DETAIL_FIELDS)
        - DESTROY: .only() minimo (Zero-Trust DML)

        Filtros soportados:
        - naturaleza: VENTA|COMPRA
        - nit: busca en emisor_nit o receptor_nit
        - estado: filtro exacto
        - search: busqueda general (Tabulator)
        """
        search = self.request.query_params.get("search", None)

        if self.action == "list":
            qs = self.get_qs_list(search=search)
        elif self.action == "retrieve":
            qs = self.get_qs_detail()
        elif self.action == "destroy":
            qs = Factura.objects.only("id", "estado", "sede_id")
        elif self.action in ("partial_update", "update", "cambiar_estado"):
            qs = Factura.objects.all()
        else:
            qs = self.get_qs_list(search=search)

        request = self.request

        if (nat := request.GET.get("naturaleza")) and nat in ("VENTA", "COMPRA"):
            qs = qs.filter(naturaleza=nat)

        if nit := request.GET.get("nit"):
            qs = qs.filter(Q(emisor_nit__icontains=nit) | Q(receptor_nit__icontains=nit))

        if estado := request.GET.get("estado"):
            qs = qs.filter(estado=estado)

        if tipo_impuesto := request.GET.get("tipo_impuesto"):
            qs = qs.filter(impuestos_desglosados__tipo_impuesto=tipo_impuesto).distinct()

        return qs.order_by("-fecha_emision", "-id")

    @staticmethod
    def _filtra_por_estado(request) -> bool:
        """True si DataTables envio un filtro en la columna 4 (Estado DIAN)."""
        columnas = request.data.get("columns") if hasattr(request.data, "get") else None
        if (
            not isinstance(columnas, list)
            or len(columnas) <= 4
            or not isinstance(columnas[4], dict)
        ):
            return False
        busqueda = columnas[4].get("search")
        return bool(isinstance(busqueda, dict) and str(busqueda.get("value") or "").strip())

    @action(detail=False, methods=["post"], url_path="dt")
    def dt(self, request):
        """
        DataTables 3.x server-side (mismo patron ya validado en Ventas/Bancos
        -- ver docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md). Sirve
        las 2 pestanas del listado (Ventas/Compras de Facturas) via el query
        param ?naturaleza=venta|compra en la URL del ajax (fijo por pestana,
        no un filtro editable por el usuario -- distinto de columns[i] que
        si lo son). Reemplaza FacturaTable/FacturaTableView (django-tables2,
        retirados) para la grilla.
        """
        naturaleza = (request.query_params.get("naturaleza") or "venta").upper()
        if naturaleza not in (Factura.Naturaleza.VENTA, Factura.Naturaleza.COMPRA):
            naturaleza = Factura.Naturaleza.VENTA

        base_qs = self.get_qs_list().filter(naturaleza=naturaleza)
        # Las anuladas (p. ej. por nota credito total) no cuentan en el listado, salvo que el usuario
        # filtre por estado (columna 4): asi el conteo es el de las facturas vigentes.
        if not self._filtra_por_estado(request):
            base_qs = base_qs.exclude(estado=Factura.Estado.ANULADA)

        spec = DataTableSpec(
            fields_map={
                0: "numero",
                2: "payment_due_date",
                3: "total",
                4: "estado",
                5: "estado_pago",
            },
            search_fields=["numero", "cufe", "receptor_razon_social", "emisor_razon_social"],
            base_qs=base_qs,
            serializer=FacturaListSerializer,
            column_filters={
                0: ColumnFilter("numero", ColumnFilterType.ICONTAINS),
                2: ColumnFilter("payment_due_date", ColumnFilterType.DATE_RANGE),
                3: ColumnFilter("total", ColumnFilterType.NUMBER_RANGE),
                4: ColumnFilter("estado", ColumnFilterType.EXACT),
                5: ColumnFilter("estado_pago", ColumnFilterType.EXACT),
                6: ColumnFilter("cotizacion_numero", ColumnFilterType.ICONTAINS),
                # IVA AIU: chips «AIU» / «Revisar AIU» (columna de acciones, sin buscador propio)
                7: ColumnFilter("modalidad_iva", ColumnFilterType.EXACT),
            },
        )
        return DataTableServer(spec).handle(request)

    # WARNING: [PERF-N1] N+1 en el listado: FacturaListSerializer.get_retefuente/
    # get_reteica/get_reteiva llamaban a obj.total_retencion_fuente/etc (una query
    # por tipo por fila -- 3 queries x 20 filas = 60 queries extra solo para
    # retenciones). Se intercepta paginate_queryset() (sin reescribir list(), que
    # sigue siendo el ModelViewSet por defecto) para construir un solo mapa
    # {factura_id: {tipo: monto}} con una unica query agrupada y pasarlo al
    # serializer via contexto. Las demas fuentes de N+1 de este mismo listado
    # (cliente/proveedor bridge, banco) quedan documentadas en REPORTE_FASE_4.md
    # como seguimiento pendiente, no resueltas en este cambio.
    def paginate_queryset(self, queryset):
        page = super().paginate_queryset(queryset)
        rows = page if page is not None else queryset
        self._retenciones_map = self._build_retenciones_map(rows)
        return page

    def _build_retenciones_map(self, facturas):
        ids = [f.id for f in facturas]
        if not ids:
            return {}
        from apps.contabilidad.services.retenciones_service import RetencionesService

        try:
            return RetencionesService.totales_retenciones_por_documentos(
                documento_origen_app="facturas",
                documento_origen_modelo="Factura",
                documento_origen_ids=ids,
            )
        except Exception:
            return {}

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        if hasattr(self, "_retenciones_map"):
            ctx["retenciones_map"] = self._retenciones_map
        return ctx

    def get_serializer_class(self):
        """
        Selecciona el serializer según la acción.

        # WARNING: v2.61.2: Acciones @action que no usan serializer retornan None.
        # WARNING: v2.95: PATCH (partial_update) usa FacturaWriteSerializer con permisos de escritura
        """
        # # WARNING: v2.61.2: Acciones que no usan serializer (trabajan directamente con request.data)
        if self.action in [
            "create-from-dto",
            "upload-ubl",
            "upload-document",
            "summary",
            "xml",
            "app-response",
            "gestor-offcanvas",
            "lista-centro-costos",
            "por_estado",
            "cambiar_estado",
        ]:
            return None

        if self.action == "list":
            return FacturaListSerializer
        elif self.action in ["partial_update", "update"]:
            return FacturaWriteSerializer
        return FacturaDetailSerializer

    def get_serializer(self, *args, **kwargs):
        """
        # WARNING: v2.61.2: Si get_serializer_class retorna None, no crear serializer.
        Esto evita errores cuando las acciones @action no usan serializer.
        """
        serializer_class = self.get_serializer_class()
        if serializer_class is None:
            return None
        return super().get_serializer(*args, **kwargs)

    def update(self, request: Request, *args, **kwargs) -> Response:
        """
        Bloqueado: Las facturas son inmutables.

        # WARNING: IMPORTANTE: Las facturas NO pueden ser editadas.
        Las correcciones se realizan mediante Notas Crédito/Débito.

        Returns:
            405 Method Not Allowed
        """
        return Response(
            {
                "detail": "Las facturas son documentos contables inmutables. "
                "Las correcciones se realizan mediante Notas Crédito/Débito."
            },
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    def partial_update(self, request: Request, *args, **kwargs) -> Response:
        """
        Edición limitada: Solo campos permitidos via Service Layer.

        # WARNING: SINTEL v3.5: Delegación a BusinessService para validación y sanitización.
        """
        factura = self.get_object()

        try:
            with transaction.atomic():
                factura = FacturaBusinessService.actualizar_factura_limitado(
                    factura=factura,
                    data=request.data,
                )

            serializer = self.get_serializer(factura)
            return Response(serializer.data, status=status.HTTP_200_OK)

        except ValidationError as e:
            return Response(e.detail, status=status.HTTP_400_BAD_REQUEST)
        except DjangoValidationError as e:
            msgs = e.messages if hasattr(e, "messages") else [str(e)]
            return Response(
                {"error": "validation_error", "detail": msgs}, status=status.HTTP_400_BAD_REQUEST
            )
        except (ValueError, IntegrityError, ProtectedError) as e:
            return Response(
                {"error": "update_failed", "detail": str(e)}, status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            log_up.error(
                f"[facturas:partial_update] Unexpected error: {str(e)}",
                extra={"factura_id": factura.id},
            )
            return Response(
                {
                    "error": "internal_error",
                    "detail": "Ocurrió un error inesperado al actualizar la factura.",
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    def create(self, request: Request, *args, **kwargs) -> Response:
        """
        Bloqueado: Las facturas solo se crean mediante importación UBL.

        # WARNING: IMPORTANTE: Las facturas son documentos históricos importados.
        No se pueden crear manualmente. Use /upload-ubl/ o /create-from-dto/.

        Returns:
            405 Method Not Allowed
        """
        return Response(
            {
                "detail": "Las facturas son documentos históricos importados. "
                "Use /api/v1/facturas/upload-ubl/ para importar desde XML UBL."
            },
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    def destroy(self, request: Request, *args, **kwargs) -> Response:
        """
        Eliminación directa de facturas — SOLO para facturas en BORRADOR.

        # REM P0-01 (2026-08-28, docs/remediation/REM-P0-01.md): la política
        v2.95 de abajo (histórica) permitía hard-delete sin restricciones,
        incluso de una factura ACEPTADA con CUFE ya reconocido por la DIAN,
        dejando huérfano el AsientoContable ya extraído por Contabilidad
        (que solo extrae facturas en estado ACEPTADA). Corregido: ahora
        FacturaBusinessService.eliminar_factura() bloquea el DELETE si
        `estado != BORRADOR`. Para anular una factura ya enviada/aceptada,
        use `cambiar_estado` → ANULADA (preserva trazabilidad fiscal).

        # WARNING: POLÍTICA v2.95 (histórica, ya NO vigente sin más):
        - La factura puede eliminarse incluso si tiene notas de crédito asociadas.
        - La inmutabilidad solo aplica para EDICIÓN (update/partial_update), no para eliminación.
        - Esto sigue siendo cierto ÚNICAMENTE para facturas en BORRADOR.

        # WARNING: MAPEO DE ERRORES:
        - 404 si no existe (DRF maneja automáticamente)
        - 400 si el estado no es BORRADOR (REM P0-01)
        - 409 si hay dependencias protegidas a nivel de base de datos (ProtectedError/IntegrityError)
        - 204 si borra ok

        # WARNING: v2.95: Service Layer Pattern - Usa services.eliminar_factura()

        Returns:
            204 No Content si se elimina exitosamente
            400 Bad Request si la factura no está en BORRADOR (REM P0-01)
            409 Conflict solo si hay restricciones de integridad a nivel de BD (muy raro)
            500 Internal Server Error solo para errores inesperados
        """
        log_del = logging.getLogger("facturas.delete")

        try:
            instance = self.get_object()  # Si no existe -> DRF lanza 404 automáticamente

            # # WARNING: v2.95: Eliminación directa sin validaciones de negocio
            # Se eliminan todas las restricciones de CUFE, estado, notas de crédito, etc.
            # La eliminación se permite siempre, excepto por restricciones de integridad de BD

            # Guardar datos ANTES de eliminar (avoid refresh_from_db() en instancia deletada)
            factura_id = instance.id
            factura_numero = instance.numero
            factura_cufe = instance.cufe
            factura_estado = instance.estado

            # Eliminar usando servicio (a través del mixin de herencia)
            self.service_eliminar(instance)

            log_del.info(
                "delete_ok",
                extra=safe_extra(
                    {
                        "id": factura_id,
                        "numero": factura_numero,
                        "cufe": factura_cufe,
                        "estado": factura_estado,
                    }
                ),
            )

            resp = Response(status=status.HTTP_204_NO_CONTENT)
            resp["HX-Trigger"] = "listaFacturasChanged"
            return resp

        except Http404:
            raise
        except ProtectedError as ex:
            # Solo errores de integridad a nivel de BD (muy raro, solo si hay FK con PROTECT)
            log_del.warning(
                "protected_relation",
                extra=safe_extra(
                    {
                        "error": str(ex)[:200],
                    }
                ),
            )
            return Response(
                {
                    "error": "protected_relation",
                    "message": "Existen registros relacionados que impiden la eliminación a nivel de base de datos.",
                },
                status=status.HTTP_409_CONFLICT,
            )
        except IntegrityError as ex:
            # Solo errores de integridad a nivel de BD
            log_del.warning(
                "integrity_error",
                extra=safe_extra(
                    {
                        "error": str(ex)[:200],
                    }
                ),
            )
            return Response(
                {
                    "error": "integrity_error",
                    "message": "No se puede eliminar por restricciones de integridad de base de datos.",
                },
                status=status.HTTP_409_CONFLICT,
            )
        except ValidationError as ex:
            # REM P0-01: FacturaBusinessService.eliminar_factura() bloquea el
            # hard-delete de facturas fuera de BORRADOR. Sin esta rama, el
            # except Exception generico de abajo la convertia en un 500
            # enganoso ("No fue posible eliminar la factura") en vez de un
            # 400 con el mensaje real ("use anulacion, no DELETE").
            log_del.info(
                "delete_blocked_by_estado",
                extra=safe_extra(
                    {
                        "detail": str(ex.detail)[:200],
                    }
                ),
            )
            return Response(
                {"error": "invalid_state", "message": ex.detail}, status=status.HTTP_400_BAD_REQUEST
            )
        except Exception:
            # Loggea el ex pero no expongas detalles sensibles
            log_del.exception("delete_failed")
            return Response(
                {"error": "delete_failed", "message": "No fue posible eliminar la factura."},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @action(detail=False, methods=["get"], url_path="por-estado")
    def por_estado(self, request: Request) -> Response:
        """
        Filtra facturas por estado.

        GET /api/v1/facturas/por-estado/?estado=ACEPTADA

        Params:
            estado (str): Uno de BORRADOR|ENVIADA|ACEPTADA|RECHAZADA|ANULADA

        Returns:
            200 OK con lista paginada de facturas del estado solicitado.
            400 Bad Request si falta el parametro estado.
        """
        estado = request.query_params.get("estado")
        if not estado:
            return Response(
                {"error": "missing_param", "detail": "El parametro 'estado' es obligatorio."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        valid_states = {choice[0] for choice in Factura.Estado.choices}
        if estado not in valid_states:
            return Response(
                {
                    "error": "invalid_estado",
                    "detail": f"Estado invalido. Opciones: {sorted(valid_states)}",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        qs = self.get_queryset().filter(estado=estado)
        page = self.paginate_queryset(qs)
        if page is not None:
            serializer = FacturaListSerializer(page, many=True, context={"request": request})
            return self.get_paginated_response(serializer.data)

        serializer = FacturaListSerializer(qs, many=True, context={"request": request})
        return Response(serializer.data, status=status.HTTP_200_OK)

    @action(detail=True, methods=["post"], url_path="cambiar-estado")
    def cambiar_estado(self, request: Request, uuid=None) -> Response:
        """
        Cambia el estado de una factura.

        POST /api/v1/facturas/{uuid}/cambiar-estado/
        Body: {"estado": "ENVIADA"}

        Params:
            estado (str): Uno de BORRADOR|ENVIADA|ACEPTADA|RECHAZADA|ANULADA

        Returns:
            200 OK con FacturaDetailSerializer.
            400 Bad Request si el estado es invalido o falta.
        """
        nuevo_estado = request.data.get("estado")
        if not nuevo_estado:
            return Response(
                {"error": "missing_param", "detail": "El campo 'estado' es obligatorio."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        valid_states = {choice[0] for choice in Factura.Estado.choices}
        if not isinstance(nuevo_estado, str) or nuevo_estado not in valid_states:
            return Response(
                {
                    "error": "invalid_estado",
                    "detail": f"Estado invalido. Opciones: {sorted(valid_states)}",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        factura = self.get_object()

        # REM P0-02 (docs/remediation/REM-P0-02.md): anular (estado ->
        # ANULADA) es la "anulacion" explicita que PeriodoContable.__doc__
        # dice que debe bloquearse en periodos cerrados. Otras transiciones
        # (ENVIADA/ACEPTADA/RECHAZADA/ERROR_TRANSMISION) quedan fuera de este
        # guard -- son parte del ciclo administrativo de sincronizacion con
        # el portal DIAN, no una "edicion" de negocio del documento.
        if nuevo_estado == Factura.Estado.ANULADA:
            from apps.contabilidad.services.selectors import verificar_periodo_cerrado

            cerrado, periodo_nombre = verificar_periodo_cerrado(factura.fecha_emision)
            if cerrado:
                return Response(
                    {
                        "error": "periodo_cerrado",
                        "detail": (
                            f"No se puede anular esta factura: su fecha de emision "
                            f"({factura.fecha_emision}) pertenece al periodo contable "
                            f"'{periodo_nombre}', que ya esta CERRADO."
                        ),
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

        if nuevo_estado == Factura.Estado.ANULADA:
            try:
                GobernanzaFactura.validar_anulacion(GobernanzaFactura.reglas_de(factura), factura)
            except ValidationError as exc:
                return Response(exc.detail, status=status.HTTP_400_BAD_REQUEST)

        estado_anterior = factura.estado
        try:
            factura = FacturaCRUDService.actualizar(factura, {"estado": nuevo_estado})
        except Exception as e:
            log_up.error(
                f"[facturas:cambiar_estado] Error: {e}", extra={"factura_uuid": str(factura.uuid)}
            )
            return Response(
                {"error": "update_failed", "detail": str(e)},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if nuevo_estado == Factura.Estado.ANULADA and estado_anterior != Factura.Estado.ANULADA:
            # CXP-008: cierra la CuentasPagar materializada (si existe) con
            # saldo pendiente -- antes de esta correccion la obligacion
            # quedaba activa pese a anularse la factura que la originaba.
            FacturaBusinessService.reversar_cxp_por_anulacion(factura)

        serializer = FacturaDetailSerializer(factura, context={"request": request})
        return Response(serializer.data, status=status.HTTP_200_OK)

    def _resolver_transporte_dian(self, request):
        """
        FISCAL-02B: por defecto SIEMPRE `None` -> `ElectronicInvoiceApplicationService`
        usa `NullTransportAdapter` (honesto: "no hay adaptador real
        configurado", nunca finge una transmision). `MockTransportAdapter`
        SOLO se activa si `settings.FISCAL_ALLOW_MOCK_TRANSPORT=True`
        (debe estar desactivado en produccion, pensado para entornos de
        desarrollo/QA) Y el request trae `?_mock_scenario=TEST_ACCEPTED`
        explicito -- nunca implicito. Ver docs/fiscal/FISCAL_02B_VALIDACION_FUNCIONAL.md.
        """
        mock_scenario = request.query_params.get("_mock_scenario")
        if mock_scenario and getattr(settings, "FISCAL_ALLOW_MOCK_TRANSPORT", False):
            from apps.core.dian import MockTransportAdapter

            return MockTransportAdapter(scenario=mock_scenario)
        return None

    @staticmethod
    def _serializar_resultado_transmision(factura, resultado_dict, request):
        resultado = resultado_dict["resultado"]
        transmision = resultado_dict.get("transmision")
        return {
            "factura": FacturaDetailSerializer(factura, context={"request": request}).data,
            "resultado": {
                "success": resultado.success,
                "status": resultado.status,
                "track_id": resultado.track_id,
                "response_code": resultado.response_code,
                "response_message": resultado.response_message,
                "errors": resultado.errors,
            },
            "transmision": {
                "transmission_id": str(transmision.transmission_id),
                "environment": transmision.environment,
                "status": transmision.status,
                "submitted_at": transmision.submitted_at,
                "responded_at": transmision.responded_at,
            }
            if transmision
            else None,
        }

    @action(detail=True, methods=["post"], url_path="transmitir")
    def transmitir(self, request: Request, uuid=None) -> Response:
        """
        Transmite la factura al transporte electronico DIAN (FISCAL-02B).

        POST /api/v1/facturas/{uuid}/transmitir/

        Por defecto usa `NullTransportAdapter` -- SIEMPRE responde honesto
        que no hay transporte real configurado (ver docs/fiscal/
        DIAN_TRANSPORT_AUDIT.md). Nunca marca una factura como ACEPTADA
        sin una respuesta real detras. Idempotente: si la factura ya esta
        ENVIADA/ACEPTADA, retorna 400 explicito en vez de reenviar.
        """
        factura = self.get_object()

        try:
            resultado = ElectronicInvoiceApplicationService.transmitir(
                factura,
                transport=self._resolver_transporte_dian(request),
            )
        except ValueError as exc:
            return Response(
                {"error": "invalid_operation", "detail": str(exc)},
                status=status.HTTP_400_BAD_REQUEST,
            )

        return Response(
            self._serializar_resultado_transmision(resultado["factura"], resultado, request),
            status=status.HTTP_200_OK,
        )

    @action(detail=True, methods=["post"], url_path="reconciliar")
    def reconciliar(self, request: Request, uuid=None) -> Response:
        """
        Consulta el estado real de la ultima transmision de la factura
        (FISCAL-02B) -- para resolver un intento AMBIGUO (timeout/error de
        red sin confirmar). No crea un intento nuevo.

        POST /api/v1/facturas/{uuid}/reconciliar/
        """
        factura = self.get_object()

        try:
            resultado = ElectronicInvoiceApplicationService.reconciliar(
                factura,
                transport=self._resolver_transporte_dian(request),
            )
        except ValueError as exc:
            return Response(
                {"error": "no_transmission", "detail": str(exc)}, status=status.HTTP_404_NOT_FOUND
            )

        return Response(
            self._serializar_resultado_transmision(resultado["factura"], resultado, request),
            status=status.HTTP_200_OK,
        )

    @staticmethod
    def _decimales_a_str(valor):
        """Decimal -> str recursivo (dict/list), para serializar `get_summary()` sin perder
        precision en JSON. `por_estado_pago` (PLAN_SSOT_PAGOS_FACTURACION.md, Fase 0) anida un
        dict por cada estado -- el casteo plano anterior no bajaba a ese nivel."""
        if isinstance(valor, Decimal):
            return str(valor)
        if isinstance(valor, dict):
            return {k: FacturaViewSet._decimales_a_str(v) for k, v in valor.items()}
        if isinstance(valor, list):
            return [FacturaViewSet._decimales_a_str(v) for v in valor]
        return valor

    @extend_schema(
        request=ConfirmarModalidadIvaSerializer,
        responses={200: FacturaDetailSerializer},
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="confirmar-modalidad-iva",
        permission_classes=[IsAdminOrReadOnly],
    )
    def confirmar_modalidad_iva(self, request: Request, uuid=None) -> Response:
        """Confirma con soporte si la factura es de IVA AIU o normal (solo ADMIN). Saca la factura de
        la bandeja «Revisar IVA AIU»; ningun monto cambia y queda en el historial."""
        from apps.facturas.services.modalidad_iva_service import ModalidadIvaService

        datos = ConfirmarModalidadIvaSerializer(data=request.data)
        datos.is_valid(raise_exception=True)
        factura = ModalidadIvaService.confirmar(
            self.get_object(), usuario=request.user, **datos.validated_data
        )
        return Response(FacturaDetailSerializer(factura, context={"request": request}).data)

    @action(detail=True, methods=["post"], url_path="abonar")
    def abonar(self, request: Request, uuid=None) -> Response:
        """
        Registra un abono parcial sobre esta factura (Fase 3, PLAN_SSOT_PAGOS_FACTURACION.md).

        POST /api/v1/facturas/{uuid}/abonar/
        Body: {"monto": "400.00", "observaciones": "..."} ('observaciones' solo aplica a COMPRA,
        donde queda en el detalle que lee Contabilidad).

        Returns:
            200 OK con FacturaDetailSerializer (valor_pagado/estado_pago ya actualizados).
            400 Bad Request si falta el monto o la factura no es VENTA/COMPRA. En COMPRA tambien si
            supera el saldo; en VENTA se abona el saldo por cobrar (ver Cartera).
        """
        factura = self.get_object()
        monto = request.data.get("monto")
        if monto in (None, ""):
            return Response(
                {"error": "missing_param", "detail": "El campo 'monto' es obligatorio."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            with transaction.atomic():
                factura = FacturaBusinessService.registrar_abono(
                    factura, monto, request.data.get("observaciones", "")
                )
        except ValidationError as e:
            return Response(e.detail, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            log_up.error(f"Error registrando abono de {uuid}: {e}", exc_info=True)
            return Response(
                {"error": "abono_fallido", "detail": str(e)}, status=status.HTTP_400_BAD_REQUEST
            )
        serializer = self.get_serializer(factura)
        return Response(serializer.data, status=status.HTTP_200_OK)

    @action(detail=True, methods=["post"], url_path="pagar-completamente")
    def pagar_completamente(self, request: Request, uuid=None) -> Response:
        """
        Liquida el saldo restante de esta factura de una sola vez (Fase 3).

        POST /api/v1/facturas/{uuid}/pagar-completamente/

        Mismo camino que 'abonar', con monto = saldo actual (calculado en el servidor, nunca
        confiado del cliente).
        """
        factura = self.get_object()
        saldo = factura.saldo
        if saldo <= Decimal("0.00"):
            return Response(
                {"error": "sin_saldo", "detail": "Esta factura no tiene saldo pendiente."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            with transaction.atomic():
                factura = FacturaBusinessService.registrar_abono(
                    factura,
                    saldo,
                    request.data.get("observaciones", "Pago completo desde la factura"),
                )
        except ValidationError as e:
            return Response(e.detail, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            log_up.error(f"Error pagando completamente {uuid}: {e}", exc_info=True)
            return Response(
                {"error": "pago_fallido", "detail": str(e)}, status=status.HTTP_400_BAD_REQUEST
            )
        serializer = self.get_serializer(factura)
        return Response(serializer.data, status=status.HTTP_200_OK)

    @action(detail=False, methods=["get"], url_path="summary")
    def summary(self, request: Request) -> Response:
        """
        Endpoint para obtener resumen de facturación neta.

        # WARNING: v2.40: Excluye facturas con Nota de Crédito asociada.
        Retorna desglose por naturaleza (VENTA/COMPRA) con subtotal, impuestos y total neto.
        `cantidad` cuenta solo facturas vigentes; `anuladas` las ANULADAS (que no suman en nada).
        `por_estado_pago`/`saldo_pendiente` (Fase 0 de PLAN_SSOT_PAGOS_FACTURACION.md): cantidad y
        valor BRUTO (Factura.total, sin descontar NC) por cada estado de pago; `saldo_pendiente`
        es la suma de NO_PAGADA + PAGO_PARCIAL -- una aproximacion por el total de la factura, no
        el saldo exacto despues de abonos (ese detalle vive hoy en CxP/Cartera, ver el plan).

        Returns:
            {
                "ventas": {
                    "subtotal_neto": "100000.00",
                    "impuestos_neto": "19000.00",
                    "total_neto": "119000.00",
                    "cantidad": 5,
                    "anuladas": 0,
                    "por_estado_pago": {
                        "NO_PAGADA": {"cantidad": 2, "valor": "40000.00"},
                        "PAGO_PARCIAL": {"cantidad": 1, "valor": "30000.00"},
                        "PAGADA": {"cantidad": 2, "valor": "49000.00"}
                    },
                    "saldo_pendiente": "70000.00"
                },
                "compras": { ... misma forma ... }
            }
        """
        try:
            summary = self.get_summary()
            summary_serialized = self._decimales_a_str(summary)
            summary_serialized["pagos_no_gestionados"] = pagos_no_gestionados_activo()
            return Response(summary_serialized, status=status.HTTP_200_OK)
        except Exception as e:
            log_up.error(f"Error obteniendo resumen de facturación: {e}", exc_info=True)
            return Response(
                {"error": "error_calculando_resumen", "message": str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @action(detail=False, methods=["get"], url_path="lista-centro-costos")
    def lista_centro_costos(self, request):
        """
        Endpoint ligero para selección de centros de costo en Proyectos.

        # WARNING: v3.5 Zero Waste:
        - Usa selector optimizado qs_centros_costo()
        - Retorna solo ID, Número y Receptor
        """

        qs = FacturaSelectors.qs_centros_costo()

        # Serialización ligera para máxima velocidad
        data = list(qs.values("id", "numero", "receptor_razon_social"))
        return Response(data)

    def retrieve(self, request, *args, **kwargs):
        """Retorna detalle de factura con metadatos de anexos (sin contenido XML)."""
        # # WARNING: v2.61.5: Delegar queryset a get_queryset() -> qs_detail() que ya incluye
        # select_related(nota_credito, anexos) con .only(*DETAIL_FIELDS). No sobreescribir self.queryset.
        self.serializer_class = FacturaDetailSerializer
        return super().retrieve(request, *args, **kwargs)

    # # WARNING: FASE 4: Acciones detail para anexos XML delegadas a FacturaXMLMixin (el buzon IMAP vuelve en la Fase 6)

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="gestor-offcanvas",
    )
    def gestor_offcanvas(self, request):
        """
        # WARNING: v2.60: Devuelve el HTML del formulario de factura para HTMX Offcanvas.

        Endpoint: GET /api/v1/facturas/gestor-offcanvas/?id=<factura_id>

        Reglas:
        - Si recibe `id`, devuelve la factura en modo lectura (ReadOnly) si ya está emitida,
          o permite edición si es borrador.
        - Si no recibe `id`, devuelve formulario vacío para nueva factura.

        # WARNING: ZERO WASTE: Solo carga campos necesarios para el visualizador.

        Returns:
            HTML template con el formulario Offcanvas (ruta centralizada en core)
        """
        # Acepta ?id= (cargarOffcanvas) o ?uuid= (btn Ver legacy)
        factura_id = request.query_params.get("id") or request.query_params.get("uuid")
        context = {}

        # # WARNING: v2.60: Determinar qué template usar según el modo
        # - Modo simple (subida/detalle): facturas/offcanvas_crear_factura.html
        # - Modo edición completa: facturas/offcanvas_editar_factura.html
        use_simple_template = request.query_params.get("simple", "true").lower() == "true"

        if factura_id:
            try:
                # # WARNING: ZERO WASTE: Solo cargar campos necesarios para el visualizador
                # # WARNING: v2.61.2: Si es modo readonly, cargar también items para el template de solo lectura
                readonly_mode = request.query_params.get("readonly", "false").lower() == "true"
                if use_simple_template:
                    if readonly_mode:
                        # Template de solo lectura: cargar campos básicos + items
                        factura = (
                            Factura.objects.select_related("anexos")
                            .prefetch_related("items")
                            .filter(uuid=factura_id)
                            .only(
                                "id",
                                "numero",
                                "emisor_razon_social",
                                "emisor_nit",
                                "receptor_razon_social",
                                "receptor_nit",
                                "subtotal",
                                "impuestos",
                                "total",
                                "moneda",
                                "estado",
                                "fecha_emision",
                                "cufe",
                                "anexos__pdf_file",
                                "anexos__ubl_xml",
                            )
                            .first()
                        )
                    else:
                        # Template simple: solo campos básicos para detalle/subida
                        factura = (
                            Factura.objects.select_related("anexos")
                            .filter(uuid=factura_id)
                            .only(
                                "id",
                                "numero",
                                "receptor_razon_social",
                                "receptor_nit",
                                "total",
                                "moneda",
                                "estado",
                                "fecha_emision",
                                "cufe",
                                "anexos__pdf_file",
                                "anexos__ubl_xml",
                            )
                            .first()
                        )
                else:
                    # Template completo: mas campos para edicion
                    # # WARNING: v2.61.5: Zero Waste - .only() con campos necesarios para el editor
                    factura = (
                        Factura.objects.select_related("anexos")
                        .prefetch_related("items")
                        .filter(uuid=factura_id)
                        .only(
                            "id",
                            "uuid",
                            "numero",
                            "prefijo",
                            "consecutivo",
                            "tipo",
                            "estado",
                            "estado_pago",
                            "naturaleza",
                            "fecha_emision",
                            "fecha_vencimiento",
                            "emisor_nit",
                            "emisor_razon_social",
                            "emisor_direccion",
                            "emisor_email",
                            "emisor_telefono",
                            "receptor_nit",
                            "receptor_razon_social",
                            "receptor_direccion",
                            "receptor_email",
                            "receptor_telefono",
                            "moneda",
                            "categoria",
                            "forma_pago",
                            "medio_pago_codigo",
                            "payment_due_date",
                            "subtotal",
                            "impuestos",
                            "total",
                            "valor_pagado",  # PLAN_SSOT_PAGOS_FACTURACION.md Fase 3: botones Abonar/Pagar
                            "cotizacion_uuid",
                            "cotizacion_numero",
                            "cliente_uuid",
                            "proveedor_uuid",
                            "cufe",
                            "qr_url",
                            "dian_validation_code",
                            "dian_validation_desc",
                            "dian_validation_fecha",
                            "anexos__pdf_file",
                            "anexos__ubl_xml",
                            "anexos__application_response_xml",
                        )
                        .first()
                    )

                if not factura:
                    context["error"] = "Factura no encontrada."
                    return Response(context, template_name="facturas/offcanvas_crear_factura.html")

                context["factura"] = factura

                # Resolver fichas de cliente/proveedor via Bridge (sin N+1)
                from apps.facturas.services.selectors import ClienteBridge, ProveedorBridge

                if factura.cliente_uuid:
                    context["cliente_info"] = ClienteBridge.obtener_cliente_por_uuid(
                        str(factura.cliente_uuid)
                    )
                if factura.proveedor_uuid:
                    context["proveedor_info"] = ProveedorBridge.obtener_proveedor_por_uuid(
                        str(factura.proveedor_uuid)
                    )

                # Determinar si es modo lectura o edición
                # # WARNING: REGLA: Solo borradores pueden editarse
                context["readonly"] = factura.estado != Factura.Estado.BORRADOR
                context["es_emitida"] = factura.estado in [
                    Factura.Estado.ENVIADA,
                    Factura.Estado.ACEPTADA,
                    Factura.Estado.RECHAZADA,
                    Factura.Estado.ANULADA,
                ]

                # # WARNING: v2.61.2: Si es modo simple y readonly, usar template de solo lectura
                readonly_mode = request.query_params.get("readonly", "false").lower() == "true"
                if use_simple_template and (context["es_emitida"] or readonly_mode):
                    # Usar template de solo lectura si está en modo readonly o la factura está emitida
                    if readonly_mode:
                        return Response(
                            context, template_name="facturas/offcanvas_detalle_factura.html"
                        )
                    return Response(context, template_name="facturas/offcanvas_crear_factura.html")
            except Exception as e:
                log_up.warning(f"Error al obtener factura para Offcanvas: {e}", exc_info=True)
                context["error"] = "No se pudo cargar la factura."
        else:
            # Modo creación (subida de archivo)
            context["factura"] = None
            context["readonly"] = False
            context["es_emitida"] = False

            # Si es modo simple, usar template simple para subida
            if use_simple_template:
                return Response(context, template_name="facturas/offcanvas_crear_factura.html")

        # Pasar choices para selects (solo necesario para template completo)
        context["tipos_factura"] = Factura.TipoFactura.choices
        context["estados"] = Factura.Estado.choices
        context["estados_pago"] = Factura.EstadoPago.choices
        context["naturalezas"] = Factura.Naturaleza.choices
        context["categorias"] = Factura.Categoria.choices

        # Template completo para edición
        return Response(context, template_name="facturas/offcanvas_editar_factura.html")

    @action(detail=False, methods=["get"], url_path="buscar-para-movimiento")
    def buscar_para_movimiento(self, request):
        """
        Busqueda generica de Facturas ya persistidas -- usada hoy por
        Inventario (vincular movimiento) y por FACTURAS-VENTAS-COMPRAS-01
        (buscador de Venta/Compra para asociacion manual, FASE 20-21: NO
        se crea un segundo endpoint de busqueda, se reutiliza este).
        GET /api/v1/facturas/buscar-para-movimiento/?q=FV-2026-001&naturaleza=VENTA
        Retorna: [{ uuid, numero, fecha, tercero, nit, total, naturaleza }]

        FACTURAS-VENTAS-COMPRAS-01: hallazgo real -- antes solo buscaba/
        mostraba `receptor_razon_social` ("cliente"), correcto para VENTA
        (el tercero relevante es el receptor) pero incorrecto para COMPRA
        (el tercero relevante es el EMISOR/proveedor). Ahora busca en
        ambos lados y calcula el tercero correcto segun la naturaleza real
        de cada fila -- nunca por el parametro `naturaleza` de la query
        (ese solo filtra, `Factura.naturaleza` ya viene resuelta por
        FacturaBusinessService._resolver_naturaleza(), SSoT).
        """
        query = request.query_params.get("q", "").strip()
        naturaleza = request.query_params.get("naturaleza", "").strip()
        excluir_vinculadas = request.query_params.get("excluir_vinculadas", "").strip()
        # PLAN_VINCULAR_FACTURA_COMPRA_COMPRAS: opt-in (no cambia el
        # comportamiento por defecto de otros consumidores, ej. Inventario/
        # Ventas) -- Compras pide buscar solo por numero o proveedor
        # (nombre/NIT), nunca por CUFE (identificador DIAN largo/opaco, no
        # es lo que un usuario "busca por nombre").
        sin_cufe = request.query_params.get("sin_cufe", "").strip() == "1"

        if len(query) < 2:
            return Response([], status=status.HTTP_200_OK)

        qs = Factura.objects.only(
            "uuid",
            "numero",
            "fecha_emision",
            "cufe",
            "emisor_razon_social",
            "emisor_nit",
            "receptor_razon_social",
            "receptor_nit",
            "total",
            "naturaleza",
        )

        # Busqueda por numero, CUFE (salvo sin_cufe=1), o tercero (emisor O
        # receptor -- FASE 21)
        filtro_busqueda = (
            Q(numero__icontains=query)
            | Q(emisor_razon_social__icontains=query)
            | Q(emisor_nit__icontains=query)
            | Q(receptor_razon_social__icontains=query)
            | Q(receptor_nit__icontains=query)
        )
        if not sin_cufe:
            filtro_busqueda |= Q(cufe__icontains=query)
        qs = qs.filter(filtro_busqueda)

        # Filtro por naturaleza si se proporciona
        if naturaleza in ("VENTA", "COMPRA"):
            qs = qs.filter(naturaleza=naturaleza)

        # PLAN_VINCULAR_FACTURA_COMPRA_COMPRAS Fase 9: opt-in (no cambia el
        # comportamiento por defecto de otros consumidores, ej. Inventario)
        # -- excluye del buscador las Facturas que ya tienen un vinculo 1:1
        # operacional (OrdenCompra.factura_asociada / Venta.factura_asociada)
        # para no ofrecer como "disponible" algo que la vinculacion real
        # rechazaria de todos modos con 409.
        # Los reverse accessors solo existen con compras/ventas instaladas (PLAN 2.1).
        if excluir_vinculadas == "compra":
            qs = qs.filter(orden_compra_origen__isnull=True)
        elif excluir_vinculadas == "venta":
            qs = qs.filter(venta_origen__isnull=True)

        # Ordenar por fecha descendente, límite 20 resultados
        qs = qs.order_by("-fecha_emision")[:20]

        resultados = []
        for f in qs:
            # VENTA: el tercero relevante es el receptor (nuestro cliente).
            # COMPRA: el tercero relevante es el emisor (nuestro proveedor).
            if f.naturaleza == Factura.Naturaleza.COMPRA:
                tercero, nit = f.emisor_razon_social, f.emisor_nit
            else:
                tercero, nit = f.receptor_razon_social, f.receptor_nit
            resultados.append(
                {
                    "uuid": str(f.uuid),
                    "numero": f.numero,
                    "fecha": f.fecha_emision.strftime("%d/%m/%Y") if f.fecha_emision else "",
                    "tercero": tercero or nit or "N/A",
                    "cliente": tercero or nit or "N/A",  # compat: consumidor existente (inventario)
                    "nit": nit or "",
                    "total": str(f.total),
                    "naturaleza": f.naturaleza,
                }
            )

        return Response(resultados, status=status.HTTP_200_OK)


class ItemFacturaViewSet(BaseModelViewSet):
    """
    Endpoints para ítems de factura.

    # WARNING: NOTA: CRUD completo de ítems se recomienda gestionarlo a través de Factura (items embed).
    Este ViewSet expone list, retrieve, update (parcial) y destroy para casos específicos.
    v3.9.2: Actualización de campos item_inventario_* para vinculación.

    # WARNING: OPTIMIZACIÓN: NO usa .all(), usa only() cuando sea necesario.

    Endpoints disponibles:
    - GET /api/v1/items-factura/ (lista de ítems con filtro por factura)
    - GET /api/v1/items-factura/{uuid}/ (detalle de un ítem)
    - PATCH /api/v1/items-factura/{uuid}/ (actualizar ítem — campos item_inventario_* v3.9.2+)
    - DELETE /api/v1/items-factura/{uuid}/ (eliminar un ítem)
    """

    permission_classes = [IsAdminOrReadOnly]
    serializer_class = ItemFacturaSerializer
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ["factura_id"]
    http_method_names = ["get", "head", "options", "patch", "delete"]

    # Datos del XML UBL: no se editan por esta via (solo item_inventario_*)
    CAMPOS_FISCALES = frozenset(
        {
            "linea_id",
            "codigo",
            "descripcion",
            "cantidad",
            "unidad_medida",
            "valor_unitario",
            "porcentaje_iva",
            "orden",
        }
    )

    def update(self, request, *args, **kwargs):
        bloqueados = sorted(self.CAMPOS_FISCALES & set(request.data))
        if bloqueados:
            return Response(
                {
                    "error": "campos_inmutables",
                    "detail": (
                        f"Los campos {', '.join(bloqueados)} vienen del documento fiscal y no se "
                        "editan; solo la vinculacion con inventario (item_inventario_*)."
                    ),
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        return super().update(request, *args, **kwargs)

    def perform_destroy(self, instance):
        """Solo items de una factura en BORRADOR (recalcula los totales de la factura)."""
        FacturaBusinessService.eliminar_item_factura(instance)

    def get_queryset(self):
        """
        QuerySet optimizado - NO usa .all().
        Filtra por factura si se proporciona el parámetro factura_id o factura.
        Incluye campos de inventario para vinculación v3.9.2+.
        """

        qs = ItemFactura.objects.only(
            "id",
            "uuid",
            "factura_id",
            "linea_id",
            "codigo",
            "descripcion",
            "cantidad",
            "unidad_medida",
            "valor_unitario",
            "porcentaje_iva",
            "valor_iva",
            "porcentaje_retefuente",
            "valor_retefuente",
            "porcentaje_reteiva",
            "valor_reteiva",
            "porcentaje_reteica",
            "valor_reteica",
            "subtotal",
            "total",
            "es_servicio",
            "orden",
            "item_inventario_uuid",
            "item_inventario_tipo",
            "item_inventario_codigo",
        )

        # Filtro por factura (soporta 'factura' o 'factura_id' en query params)
        factura_id = self.request.query_params.get("factura") or self.request.query_params.get(
            "factura_id"
        )
        if factura_id:
            # El front manda el UUID publico de la factura (la regla del proyecto: lookup por uuid);
            # tambien se acepta el id numerico. Antes un UUID reventaba con ValueError (500).
            factura_id = str(factura_id).strip()
            if factura_id.isdigit():
                qs = qs.filter(factura_id=int(factura_id))
            else:
                try:
                    qs = qs.filter(factura__uuid=uuid_module.UUID(factura_id))
                except ValueError:
                    qs = qs.none()

        return qs.order_by("orden")


class NotaCreditoViewSet(BaseModelViewSet):
    """
    NOTAS CRÉDITO — Endpoints para gestión de notas crédito.

    # WARNING: REGLAS DE NEGOCIO:
    Las notas crédito son documentos históricos que corrigen facturas.
    - Solo se pueden eliminar para corregir un error de carga (rollback técnico).
    - NUNCA se pueden editar, actualizar o modificar.
    - Se crean únicamente mediante importación XML UBL (pipeline canónico).

    Endpoints permitidos:
    - GET /notas-credito/ → Lista de notas crédito (paginada)
    - GET /notas-credito/{uuid}/ → Detalle de nota crédito (read-only)
    - GET /notas-credito/{uuid}/xml/ → XML de nota crédito (artefacto pesado)
    - DELETE /notas-credito/{uuid}/ → Eliminar nota crédito (rollback de error de carga)

    Endpoints bloqueados:
    - POST /notas-credito/ → 405 Method Not Allowed (solo importación vía pipeline XML)
    - PUT /notas-credito/{uuid}/ → 405 Method Not Allowed
    - PATCH /notas-credito/{uuid}/ → 405 Method Not Allowed

    # WARNING: OPTIMIZACIÓN: NO usa .all(), usa only() para reducir SELECT.
    [OK] Escalable (millones de notas crédito)
    [OK] Artefactos pesados (XML) solo en endpoint /xml/
    """

    permission_classes = [IsAdminOrReadOnly]
    http_method_names = [
        "get",
        "head",
        "options",
        "delete",
    ]  # # WARNING: v2.40: POST eliminado (datatables deprecated)

    def get_serializer_class(self):
        """Usa ListSerializer para list, DetailSerializer para retrieve."""
        if self.action == "list":
            return NotaCreditoListSerializer
        return NotaCreditoDetailSerializer

    def get_queryset(self):
        """
        QuerySet optimizado - NO usa .all().

        # WARNING: OPTIMIZACIÓN: Para list, solo campos esenciales (sin xml_content).
        """

        if self.action == "list":
            return NotaCredito.objects.select_related("factura").only(
                "id",
                "uuid",
                "numero",
                "cude",
                "fecha_emision",
                "moneda",
                "subtotal",
                "impuestos",
                "total",
                "motivo",
                "ref_factura_numero",
                "ref_factura_cufe",
                "factura__numero",
                "factura__cufe",
                "created_at",
            )
        # Para retrieve, incluir más campos pero aún sin xml_content
        return (
            NotaCredito.objects.select_related("factura")
            .prefetch_related("items")
            .filter()
            .only(
                "id",
                "uuid",
                "numero",
                "cude",
                "fecha_emision",
                "moneda",
                "subtotal",
                "impuestos",
                "total",
                "motivo",
                "ref_factura_numero",
                "ref_factura_cufe",
                "factura__id",
                "factura__numero",
                "factura__cufe",
                "created_at",
                "updated_at",
            )
        )

    # # WARNING: DEPRECATED v2.40: Método datatables() eliminado - usar GET /api/v1/facturas/notas-credito/ con StandardResultsSetPagination

    @action(detail=True, methods=["get"], url_path="xml")
    def xml(self, request, uuid=None):
        """
        Endpoint dedicado para XML completo (artefacto pesado).

        # WARNING: ARQUITECTURA: Artefactos pesados solo en endpoints /xml/
        [OK] No se incluye en listas/detalles (optimización)
        """
        nota = self.get_object()

        if not nota.xml_content:
            return Response(
                {"error": "not_found", "message": "No se encontró XML para esta nota crédito."},
                status=status.HTTP_404_NOT_FOUND,
            )

        # Retornar XML como HttpResponse para archivos grandes
        response = HttpResponse(nota.xml_content, content_type="application/xml; charset=utf-8")
        response["Content-Disposition"] = f'inline; filename="nota_credito_{nota.numero}.xml"'
        return response

    def destroy(self, request, *args, **kwargs):
        """
        DELETE /notas-credito/{id}/ → Eliminar nota crédito (rollback técnico).

        # WARNING: REGLA: Solo para corregir errores de carga.
        # WARNING: PROTECCIÓN: OneToOneField con PROTECT evita borrado accidental de factura.
        """
        try:
            nota = self.get_object()
            FacturaBusinessService.eliminar_nota_credito(nota)
            return Response(status=status.HTTP_204_NO_CONTENT)
        except ProtectedError as e:
            log_up.warning(f"Intento de borrar nota crédito {kwargs.get('pk')} protegida: {str(e)}")
            return Response(
                {
                    "error": "protected",
                    "message": "No se puede eliminar esta nota crédito porque está protegida.",
                },
                status=status.HTTP_409_CONFLICT,
            )
