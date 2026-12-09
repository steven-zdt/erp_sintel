"""
ViewSet para Proyectos v3.5 - Alineado con Tabulator Factory y FSD

WARNING: SINTEL v3.5: API-First & Zero-Coupling
- DSV Pattern: Inyeccion de servicios via ProyectoServiceMixin
- Performance: Queries optimizadas (Zero Waste) via Selectors
"""

import logging
from decimal import Decimal

from django.http import FileResponse
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.response import Response

from apps.core.api.base import BaseModelViewSet
from apps.core.api.eliminacion import EliminacionEnCascadaMixin
from apps.core.api.mixins import ServiceErrorMixin
from apps.core.api.pagination import StandardResultsSetPagination
from apps.core.api.permissions import IsAdminOrReadOnly
from apps.core.api.renderers import SafeTemplateHTMLRenderer
from apps.core.datatable import ColumnFilter, ColumnFilterType, DataTableServer, DataTableSpec

from .. import catalogos_alcance
from ..models import (
    CotizacionCostoProyecto,
    InversionProyectoInicio,
    ItemPresupuestoProyecto,
    Proyecto,
    TareaCorta,
    TareaDiariaProyecto,
)
from ..services import (
    COTIZACION_COSTO_FIELDS,
    INVERSION_INICIO_FIELDS,
    PRESUPUESTO_ITEM_FIELDS,
    TAREA_FIELDS,
    CotizacionCostoProyectoService,
    InversionProyectoInicioService,
    PresupuestoBusinessService,
    ProyectoCierreResumenService,
    ProyectoFacturaVentaService,
    ProyectoInicioAprobacionService,
    ProyectoInicioResumenService,
    TareaCortaSelector,
    TareaCortaServiceMixin,
    TareasCortasBusinessService,
    TareasDiariasBusinessService,
)
from ..services.business_service import cerrar_proyecto_definitivamente
from ..services.estado_compras_service import EstadoComprasProyectoService
from ..services.planeacion_service import AbastecimientoService, ChecklistPlaneacionService
from .mixins import ProyectoServiceMixin
from .planeacion_tecnica_views import PlaneacionTecnicaMixin
from .serializers import (
    AlcanceProyectoVersionSerializer,
    CotizacionCostoProyectoSerializer,
    DocumentoProyectoSerializer,
    HistorialFaseProyectoSerializer,
    InversionProyectoInicioSerializer,
    ItemPresupuestoSerializer,
    ProyectoDetailSerializer,
    ProyectoListSerializer,
    TareaCortaSerializer,
    TareaDiariaSerializer,
)

try:
    from apps.inventario.models import HistorialServicio as _HistorialServicio
except ImportError:
    _HistorialServicio = None

try:
    from apps.clientes.models import Cliente as _ClienteProyecto
except ImportError:
    _ClienteProyecto = None

try:
    from apps.empleados.services.selectors import EmpleadoSelector as _EmpleadoSelector
except ImportError:
    _EmpleadoSelector = None

try:
    from apps.proveedores.models import Proveedor as _ProveedorProyecto
except ImportError:
    _ProveedorProyecto = None

try:
    from apps.facturas.services.business_service import (
        FacturaInterAppAPI as _FacturaInterAppAPI,
    )
except ImportError:
    _FacturaInterAppAPI = None

from apps.cotizaciones.models import Cotizacion as _CotizacionProyecto
from apps.perfil.services.crud_service import PerfilCRUDService

logger = logging.getLogger(__name__)


class ProyectoViewSet(
    PlaneacionTecnicaMixin,
    EliminacionEnCascadaMixin,
    ProyectoServiceMixin,
    ServiceErrorMixin,
    BaseModelViewSet,
):
    """
    ViewSet para Proyectos v3.5.
    Delegacion absoluta al Service Layer modularizado.
    """

    queryset = Proyecto.objects.none()
    pagination_class = StandardResultsSetPagination
    permission_classes = [IsAdminOrReadOnly]
    lookup_value_regex = "[0-9a-f-]{36}"

    def get_serializer_class(self):
        if self.action == "list":
            return ProyectoListSerializer
        return ProyectoDetailSerializer

    def get_queryset(self):
        """Usa el selector optimizado (Zero Waste)."""
        search = self.request.query_params.get("search", None)
        return self.proyecto_selector(search=search)

    @action(detail=False, methods=["post"], url_path="dt")
    def dt(self, request):
        """
        DataTables 3.x server-side (mismo patron ya validado en Ventas/
        Bancos/Facturas/Clientes/Proveedores/Compras/Gastos/Empleados --
        ver docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md). Reemplaza
        ProyectoTable/ProyectoTableView (django-tables2, retirados) para el
        listado principal. TareaCortaTable (panel "Tareas Cortas" dentro
        del offcanvas de detalle) NO migrada en esta pasada.
        """
        base_qs = self.proyecto_selector()

        spec = DataTableSpec(
            fields_map={
                0: "nombre",
                1: "fase_actual",
                2: "estado_tarea",
                3: "porcentaje_avance",
                4: "responsable_actual_nombre",
                5: "cliente_nombre",
            },
            search_fields=["nombre", "codigo", "cliente_nombre", "responsable_actual_nombre"],
            base_qs=base_qs,
            serializer=ProyectoListSerializer,
            column_filters={
                0: ColumnFilter("nombre", ColumnFilterType.ICONTAINS),
                1: ColumnFilter("fase_actual", ColumnFilterType.EXACT),
                2: ColumnFilter("estado_tarea", ColumnFilterType.EXACT),
                3: ColumnFilter("porcentaje_avance", ColumnFilterType.NUMBER_RANGE),
                4: ColumnFilter("responsable_actual_nombre", ColumnFilterType.ICONTAINS),
                5: ColumnFilter("cliente_nombre", ColumnFilterType.ICONTAINS),
            },
        )
        return DataTableServer(spec).handle(request)

    def get_object(self):
        """Usa el selector de detalle optimizado. Filtra por uuid (M-001 Roadmap M3)."""
        obj = self.proyecto_detail_selector(uuid=self.kwargs["uuid"])
        if not obj:
            raise NotFound("Proyecto no encontrado.")
        return obj

    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(queryset)

        if page is not None:
            serializer = self.get_serializer(page, many=True)
            return self.get_paginated_response(serializer.data)

        serializer = self.get_serializer(queryset, many=True)
        return Response(
            {"count": queryset.count(), "results": serializer.data, "next": None, "previous": None},
            status=status.HTTP_200_OK,
        )

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)

        # WARNING: Logging para debug de validacion
        if not serializer.is_valid():
            logger.error(f"[ProyectoViewSet] Validacion fallida: {serializer.errors}")
            # WARNING: [SEC-M6] Solo se loguean los nombres de campo, no los valores
            # (pueden incluir datos de cliente/presupuesto/PII).
            _campos = (
                list(request.data.keys())
                if hasattr(request.data, "keys")
                else type(request.data).__name__
            )
            logger.error(f"[ProyectoViewSet] Campos recibidos: {_campos}")
            return Response(
                {"detail": "Datos invalidos", "errors": serializer.errors},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Orquestacion via Business Service
        try:
            proyecto = self.proyecto_business_service.orchestrate_create_proyecto(
                serializer.validated_data, gobernar=True
            )
        except ValidationError as e:
            logger.error(f"[ProyectoViewSet] Error de negocio: {e.detail}")
            return Response(
                {"detail": "Error de validacion de negocio", "errors": e.detail},
                status=status.HTTP_400_BAD_REQUEST,
            )

        response_serializer = ProyectoDetailSerializer(proyecto)
        return Response(response_serializer.data, status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        proyecto = self.get_object()
        serializer = self.get_serializer(proyecto, data=request.data)
        serializer.is_valid(raise_exception=True)

        proyecto = self.proyecto_business_service.orchestrate_update_proyecto(
            proyecto,
            serializer.validated_data,
            usuario=PerfilCRUDService.perfil_de(request.user),
        )

        response_serializer = ProyectoDetailSerializer(proyecto)
        return Response(response_serializer.data)

    def partial_update(self, request, *args, **kwargs):
        proyecto = self.get_object()
        serializer = self.get_serializer(proyecto, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)

        proyecto = self.proyecto_business_service.orchestrate_update_proyecto(
            proyecto,
            serializer.validated_data,
            usuario=PerfilCRUDService.perfil_de(request.user),
        )

        response_serializer = ProyectoDetailSerializer(proyecto)
        return Response(response_serializer.data)

    @action(detail=True, methods=["post"], url_path="avanzar-fase")
    def avanzar_fase(self, request, uuid=None):
        """
        POST /api/v1/proyectos/{id}/avanzar-fase/
        """
        proyecto = self.get_object()
        nueva_fase = request.data.get("fase")
        responsable_id = request.data.get("responsable_id", None)
        responsable_nombre = request.data.get("responsable_nombre", None)
        motivo = request.data.get("motivo", "")
        usuario = PerfilCRUDService.perfil_de(request.user)

        if not nueva_fase or not isinstance(nueva_fase, str):
            return Response(
                {"detail": 'El campo "fase" es requerido (texto).'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            # cambiar_fase_proyecto() ya valida la transicion (maquina de
            # estados estricta), resuelve el gate documental, y PERSISTE
            # fase_actual + responsable + HistorialFaseProyecto todo dentro
            # de su propia transaccion atomica (Fase 4) -- no hace falta un
            # save_proyecto() adicional aqui solo para la fase.
            proyecto = self.proyecto_business_service.cambiar_fase_proyecto(
                proyecto,
                nueva_fase,
                responsable_id,
                responsable_nombre,
                usuario=usuario,
                motivo=motivo,
            )
            self.proyecto_business_service.calcular_indicadores_financieros(proyecto)

            response_serializer = ProyectoDetailSerializer(proyecto)
            return Response(response_serializer.data)

        except ValidationError as e:
            detail = e.detail if hasattr(e, "detail") else {"detail": str(e)}
            return Response(detail, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=["get", "post"], url_path="documentos")
    def documentos(self, request, uuid=None):
        """
        GET  /api/v1/proyectos/{uuid}/documentos/  -- lista el expediente documental activo.
        POST /api/v1/proyectos/{uuid}/documentos/  -- sube un documento nuevo (multipart).
        """
        proyecto = self.get_object()

        if request.method == "GET":
            tipo_documento = request.query_params.get("tipo_documento")
            qs = self.proyecto_documentos_service.DocumentosBusinessService.listar_documentos(
                proyecto, tipo_documento=tipo_documento
            )
            serializer = DocumentoProyectoSerializer(qs, many=True, context={"request": request})
            return Response(serializer.data)

        archivo = request.FILES.get("archivo")
        tipo_documento = request.data.get("tipo_documento")
        if not archivo or not tipo_documento:
            return Response(
                {"detail": 'Los campos "archivo" y "tipo_documento" son requeridos.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        usuario = PerfilCRUDService.perfil_de(request.user)
        try:
            documento = self.proyecto_documentos_service.DocumentosBusinessService.crear_documento(
                proyecto,
                tipo_documento=tipo_documento,
                archivo=archivo,
                fase=request.data.get("fase") or None,
                fecha_documento=request.data.get("fecha_documento") or None,
                observaciones=request.data.get("observaciones", ""),
                subido_por=usuario,
                nombre=request.data.get("nombre", ""),
            )
        except ValidationError as e:
            detail = e.detail if hasattr(e, "detail") else {"detail": str(e)}
            return Response(detail, status=status.HTTP_400_BAD_REQUEST)

        serializer = DocumentoProyectoSerializer(documento, context={"request": request})
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @action(
        detail=True, methods=["delete"], url_path="documentos/(?P<documento_uuid>[0-9a-f-]{36})"
    )
    def documento_detalle(self, request, uuid=None, documento_uuid=None):
        """DELETE /api/v1/proyectos/{uuid}/documentos/{documento_uuid}/ -- desactiva (soft-delete)."""
        proyecto = self.get_object()
        documento = self.proyecto_documentos_service.DocumentosBusinessService.obtener_documento(
            proyecto, documento_uuid
        )
        if not documento:
            raise NotFound("Documento no encontrado para este proyecto.")

        self.proyecto_documentos_service.DocumentosBusinessService.desactivar_documento(documento)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(
        detail=True,
        methods=["get"],
        url_path="documentos/(?P<documento_uuid>[0-9a-f-]{36})/descargar",
    )
    def documento_descargar(self, request, uuid=None, documento_uuid=None):
        """
        GET /api/v1/proyectos/{uuid}/documentos/{documento_uuid}/descargar/

        Descarga autenticada -- el archivo vive en storage privado (nunca en
        MEDIA_ROOT/nginx publico). Doble verificacion: el documento debe
        pertenecer EXACTAMENTE a este proyecto, asi que un UUID valido de
        otro proyecto siempre da 404, nunca el
        archivo. Ver Fase 7 (seguridad de archivos).
        """
        proyecto = self.get_object()
        documento = self.proyecto_documentos_service.DocumentosBusinessService.obtener_documento(
            proyecto, documento_uuid
        )
        if not documento or not documento.archivo:
            raise NotFound("Documento no encontrado para este proyecto.")

        response = FileResponse(
            documento.archivo.open("rb"),
            as_attachment=True,
            filename=documento.nombre or documento.archivo.name.rsplit("/", 1)[-1],
        )
        return response

    @action(detail=True, methods=["get"], url_path="historial-fases")
    def historial_fases(self, request, uuid=None):
        """GET /api/v1/proyectos/{uuid}/historial-fases/ -- solo lectura, append-only."""
        proyecto = self.get_object()
        historial = proyecto.historial_fases.select_related("usuario__user").all()
        serializer = HistorialFaseProyectoSerializer(historial, many=True)
        return Response(serializer.data)

    @action(detail=True, methods=["get"], url_path="alcance-versiones")
    def alcance_versiones(self, request, uuid=None):
        """GET /api/v1/proyectos/{uuid}/alcance-versiones/ -- historial del alcance (solo lectura)."""
        proyecto = self.get_object()
        versiones = proyecto.versiones_alcance.select_related("usuario__user").all()
        return Response(AlcanceProyectoVersionSerializer(versiones, many=True).data)

    @action(detail=True, methods=["post"], url_path="alcance-cambio")
    def alcance_cambio(self, request, uuid=None):
        """
        POST /api/v1/proyectos/{uuid}/alcance-cambio/ -- cambio del alcance ya confirmado.
        Cuerpo: tipo_cambio, motivo, referencia_aprobacion (si aplica) + los campos a cambiar.
        """
        from ..services import alcance_service

        proyecto = self.get_object()
        datos = dict(request.data.items()) if hasattr(request.data, "items") else {}
        meta = {k: datos.pop(k, "") for k in ("tipo_cambio", "motivo", "referencia_aprobacion")}
        serializer = self.get_serializer(proyecto, data=datos, partial=True)
        serializer.is_valid(raise_exception=True)
        campos = {
            k: v
            for k, v in serializer.validated_data.items()
            if k in alcance_service.CAMPOS_VERSIONADOS
        }
        version = alcance_service.registrar_cambio(
            proyecto,
            campos,
            meta["tipo_cambio"],
            meta["motivo"],
            meta["referencia_aprobacion"],
            usuario=PerfilCRUDService.perfil_de(request.user),
        )
        return Response(
            AlcanceProyectoVersionSerializer(version).data, status=status.HTTP_201_CREATED
        )

    @action(detail=True, methods=["get"], url_path="gastos")
    def gastos(self, request, uuid=None):
        """
        GET /api/v1/proyectos/{uuid}/gastos/ -- lista de DocumentoSoporte
        (Gastos) asociados a este proyecto (GASTOS_PROYECTOS_01, Pull Model
        via UUID opaco). Solo lectura -- la asociacion/desvinculacion se hace
        editando el Gasto directamente (PATCH /api/v1/gastos/{uuid}/ con
        proyecto_uuid), no hay endpoint duplicado aqui.
        """
        proyecto = self.get_object()
        from apps.gastos.services.selectors import DocumentoSelector

        gastos_qs = DocumentoSelector.get_by_proyecto(proyecto.uuid)
        items = [
            {
                "uuid": str(g.uuid),
                "fecha": g.fecha.isoformat() if g.fecha else None,
                "numero_documento": g.numero_documento,
                "proveedor_nombre": g.proveedor.razon_social if g.proveedor_id else None,
                "descripcion": g.descripcion,
                "subtotal": str(g.subtotal),
                "total": str(g.total),
                "activo": g.activo,
                "anulado": g.anulado,
            }
            for g in gastos_qs
        ]
        return Response(
            {
                "count": len(items),
                "costo_gastos_real": str(proyecto.costo_gastos_real),
                "results": items,
            }
        )

    @action(detail=True, methods=["get"], url_path="gastos-no-facturables")
    def gastos_no_facturables(self, request, uuid=None):
        """
        GET /api/v1/proyectos/{uuid}/gastos-no-facturables/ -- bloque de
        solo lectura "Gastos No Facturables" de la Fase 3 (Ejecucion)
        (PLAN_PROYECTOS_FASE_3_EJECUCION_TIEMPOS_GASTOS_NO_FACTURABLES,
        Seccion 42). Distinto del endpoint `gastos()` arriba: este filtra
        por `facturable=False` y no expone `costo_gastos_real` (ese KPI
        sigue siendo el costo TOTAL de gastos, cualquier valor de
        `facturable`). Solo lectura -- no hay crear/editar/eliminar aqui.
        """
        proyecto = self.get_object()
        from ..services import GastosProyectoService

        resumen = GastosProyectoService.get_resumen_gastos_no_facturables(proyecto)
        return Response(resumen)

    @action(detail=True, methods=["get"], url_path="ordenes-compra")
    def ordenes_compra(self, request, uuid=None):
        """
        GET /api/v1/proyectos/{uuid}/ordenes-compra/ -- bloque "Compras del
        Proyecto" (PLAN_INTEGRACION_PROYECTOS_ORDENES_COMPRA_VENTA_OPCIONAL.md
        Paso 8.2 / FASE 5): Ordenes de Compra asociadas + resumen financiero
        (comprometido/recibido/pendiente). Import local de Compras (Bridge,
        mismo patron que gastos() arriba) -- la direccion de dependencia real
        es compras -> proyectos (OrdenCompra.proyecto); Proyecto solo
        CONSULTA, nunca importa Compras a nivel de modulo.
        """
        proyecto = self.get_object()
        from apps.compras.services.selectors import OrdenCompraSelector

        resumen = OrdenCompraSelector.get_resumen_proyecto(proyecto.uuid)
        ordenes_qs = OrdenCompraSelector.get_by_proyecto(proyecto.uuid)

        ordenes = []
        for orden in ordenes_qs:
            # [SHIELD] valor_recibido viene de una expresion con division
            # (IVA/100) via join -- Postgres/Decimal pueden normalizarla a
            # una escala rara (ej. Decimal('0E-24')) aun siendo cero exacto;
            # quantize() antes de usarla en aritmetica o de serializarla.
            recibido = (orden.valor_recibido or Decimal("0.00")).quantize(Decimal("0.01"))
            ordenes.append(
                {
                    "uuid": str(orden.uuid),
                    "numero_documento": orden.numero_documento or f"OC-{orden.consecutivo}",
                    "proveedor": orden.proveedor.razon_social if orden.proveedor_id else None,
                    "fecha": orden.fecha.isoformat() if orden.fecha else None,
                    "fecha_entrega": orden.fecha_entrega.isoformat()
                    if orden.fecha_entrega
                    else None,
                    "estado": orden.estado,
                    "subtotal": str(orden.subtotal),
                    "impuestos": str(orden.impuestos),
                    "total": str(orden.total),
                    "total_recibido": str(recibido),
                    "saldo_pendiente": str(orden.total - recibido),
                }
            )

        return Response(
            {
                "cantidad_ordenes": resumen["cantidad_ordenes"],
                "comprometido": str(resumen["comprometido"]),
                "recibido": str(resumen["recibido"]),
                "pendiente": str(resumen["pendiente"]),
                "ordenes": ordenes,
            }
        )

    @action(detail=True, methods=["get"], url_path="ordenes-compra/disponibles")
    def ordenes_compra_disponibles(self, request, uuid=None):
        """
        GET /api/v1/proyectos/{uuid}/ordenes-compra/disponibles/?search=... --
        buscador server-side (FASE 5 del plan) de Ordenes APROBADAS sin
        Proyecto. Solo
        devuelve resultados mientras el Proyecto esta en BORRADOR (Regla B /
        FASE 6) -- el backend protege la misma regla que oculta el boton
        "Agregar Orden de Compra" en la UI.
        """
        proyecto = self.get_object()
        if proyecto.fase_actual != "BORRADOR":
            return Response(
                {
                    "cantidad": 0,
                    "ordenes": [],
                    "detail": (
                        "Solo se pueden agregar ordenes de compra mientras el "
                        "proyecto esta en fase Borrador."
                    ),
                }
            )

        from apps.compras.services.selectors import OrdenCompraSelector

        search = request.query_params.get("search")
        ordenes_qs = OrdenCompraSelector.get_disponibles_para_proyecto(search=search)[:50]

        ordenes = [
            {
                "uuid": str(orden.uuid),
                "numero_documento": orden.numero_documento or f"OC-{orden.consecutivo}",
                "proveedor": orden.proveedor.razon_social if orden.proveedor_id else None,
                "fecha": orden.fecha.isoformat() if orden.fecha else None,
                "total": str(orden.total),
                "estado": orden.estado,
            }
            for orden in ordenes_qs
        ]
        return Response({"cantidad": len(ordenes), "ordenes": ordenes})

    @action(detail=True, methods=["post"], url_path="ordenes-compra/asociar")
    def ordenes_compra_asociar(self, request, uuid=None):
        """
        POST /api/v1/proyectos/{uuid}/ordenes-compra/asociar/ -- unico punto
        de entrada para incorporar una Orden de Compra APROBADA al Proyecto
        mientras este esta en BORRADOR (Paso 7.3 del plan). Delega
        integramente a ProjectOrderAssignmentService (Compras) -- Proyecto
        nunca reimplementa esta regla (Paso 12.3: "evitar doble fuente de
        verdad").

        Body: { "orden_compra_uuid": "..." }
        """
        proyecto = self.get_object()
        orden_uuid = request.data.get("orden_compra_uuid")
        if not orden_uuid:
            return Response(
                {"detail": "El campo 'orden_compra_uuid' es requerido."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        from apps.compras.services.project_assignment_service import (
            ProjectOrderAssignmentService,
        )

        ok, result, status_code = ProjectOrderAssignmentService.asociar_orden_a_proyecto(
            orden_uuid=orden_uuid,
            proyecto_uuid=proyecto.uuid,
        )
        if not ok:
            return Response(result, status=status_code)

        from apps.compras.services.selectors import OrdenCompraSelector

        resumen = OrdenCompraSelector.get_resumen_proyecto(proyecto.uuid)
        return Response(
            {
                "detail": (
                    f"Orden de compra {result.numero_documento or result.consecutivo} "
                    f"asociada al proyecto."
                ),
                "orden_compra_uuid": str(result.uuid),
                "resumen": {
                    "cantidad_ordenes": resumen["cantidad_ordenes"],
                    "comprometido": str(resumen["comprometido"]),
                    "recibido": str(resumen["recibido"]),
                    "pendiente": str(resumen["pendiente"]),
                },
            },
            status=status_code,
        )

    @action(detail=True, methods=["get"], url_path="cotizacion-planeacion")
    def cotizacion_planeacion(self, request, uuid=None):
        """
        GET /api/v1/proyectos/{uuid}/cotizacion-planeacion/ -- Fase 5 del
        plan: cotizacion vinculada + resumen de recursos (Mano de Obra/
        Materiales/Equipos) + detalle de items, todo antes de IVA. `null`
        (HTTP 200, `{"cotizacion": null}`) si el proyecto no tiene cotizacion
        vinculada -- estado valido "Sin cotizacion" de la UI (Fase 21), no
        un error.
        """
        proyecto = self.get_object()
        resumen = self.proyecto_cotizacion_planeacion_service.obtener_resumen_cotizacion(proyecto)
        if resumen is None:
            return Response({"cotizacion": None, "resumen": None, "items": []})
        return Response(resumen)

    @action(detail=True, methods=["post"], url_path="vincular-cotizacion")
    def vincular_cotizacion(self, request, uuid=None):
        """
        POST /api/v1/proyectos/{uuid}/vincular-cotizacion/ -- unico punto de
        entrada para vincular una Cotizacion APROBADA como fuente de
        recursos/presupuesto de la Fase 2 (Planeacion). Delega integramente
        a ProyectoCotizacionPlaneacionService -- Proyecto nunca reimplementa
        esta regla (Fase 36).

        Body: { "cotizacion_uuid": "...", "confirmar_reemplazo": false }
        """
        proyecto = self.get_object()
        cotizacion_uuid = request.data.get("cotizacion_uuid")
        confirmar_reemplazo = bool(request.data.get("confirmar_reemplazo", False))

        ok, result, status_code = self.proyecto_cotizacion_planeacion_service.vincular_cotizacion(
            proyecto=proyecto,
            cotizacion_uuid=cotizacion_uuid,
            confirmar_reemplazo=confirmar_reemplazo,
        )
        if not ok:
            return Response(result, status=status_code)

        resumen = self.proyecto_cotizacion_planeacion_service.obtener_resumen_cotizacion(result)
        return Response(
            {
                "detail": f"Cotizacion {result.cotizacion.numero_cotizacion} vinculada al proyecto.",
                "cotizacion_uuid": str(result.cotizacion.uuid),
                **resumen,
            },
            status=status_code,
        )

    @action(detail=True, methods=["post"], url_path="desvincular-cotizacion")
    def desvincular_cotizacion(self, request, uuid=None):
        """
        POST /api/v1/proyectos/{uuid}/desvincular-cotizacion/ -- Fase 18:
        retira el vinculo sin borrar la Cotizacion ni los items de
        presupuesto origen=COTIZACION (quedan como historico).
        """
        proyecto = self.get_object()
        ok, result, status_code = (
            self.proyecto_cotizacion_planeacion_service.desvincular_cotizacion(proyecto=proyecto)
        )
        if not ok:
            return Response(result, status=status_code)

        return Response({"detail": "Cotizacion desvinculada del proyecto."}, status=status_code)

    @action(detail=True, methods=["post"], url_path="sincronizar-costos-cotizacion")
    def sincronizar_costos_cotizacion(self, request, uuid=None):
        """
        POST /api/v1/proyectos/{uuid}/sincronizar-costos-cotizacion/ --
        Fase 16: sincronizacion idempotente de los items origen=COTIZACION
        del Presupuesto Planeado, nunca automatica (Fase 11: accion
        explicita del usuario).
        """
        proyecto = self.get_object()

        ok, result, status_code = self.proyecto_cotizacion_planeacion_service.sincronizar_costos(
            proyecto=proyecto
        )
        if not ok:
            return Response(result, status=status_code)

        return Response({"success": True, **result}, status=status_code)

    # ==========================================================================
    # FASE 1 (INICIO): PLAN_AJUSTE_CICLO_PROYECTOS_FASE_1_VIABILIDAD_APROBACION
    # ==========================================================================

    @action(detail=True, methods=["get"], url_path="inicio")
    def inicio(self, request, uuid=None):
        """
        GET /api/v1/proyectos/{uuid}/inicio/ -- "ProyectoInicioSummary"
        (Seccion 68 del plan): supervisor, contratista, facturas de venta,
        cotizaciones de costo, inversiones reales, viabilidad y estado de
        aprobacion, todo en una sola respuesta (Seccion 69: Zero-Waste, sin
        GETs dispersos al abrir Fase 1).
        """
        proyecto = self.get_object()
        return Response(ProyectoInicioResumenService.calcular_resumen(proyecto))

    @action(detail=True, methods=["get"], url_path="cierre")
    def cierre(self, request, uuid=None):
        """
        GET /api/v1/proyectos/{uuid}/cierre/ -- "Closure Summary" (Seccion
        45 del plan): consolida Fases 1-3 (inicio, planeacion, ejecucion,
        rentabilidad final, administrativo, documentos, bloqueos de cierre)
        en una sola respuesta de solo lectura. Usado tanto por el checklist
        "Listo para Cierre" de Fase 3 como por el resumen final de Fase 4.
        """
        proyecto = self.get_object()
        return Response(ProyectoCierreResumenService.calcular_resumen(proyecto))

    # ==========================================================================
    # FASE 2 (PLANEACION OPERATIVA Y SST) y FASE 4 (CIERRE DEFINITIVO)
    # ==========================================================================

    @action(detail=True, methods=["get", "patch"], url_path="planeacion-checklist")
    def planeacion_checklist(self, request, uuid=None):
        """GET/PATCH /api/v1/proyectos/{uuid}/planeacion-checklist/ -- checklist operativo,
        documental y de SST. PATCH = "Guardar borrador" (guardado parcial, sin avanzar de fase)."""
        proyecto = self.get_object()
        if request.method == "PATCH":
            checklist = ChecklistPlaneacionService.actualizar(
                proyecto, (request.data if isinstance(request.data, dict) else request.data.dict())
            )
        else:
            checklist = ChecklistPlaneacionService.obtener_o_crear(proyecto)
        return Response(ChecklistPlaneacionService.a_dict(checklist))

    @action(detail=True, methods=["get"], url_path="abastecimiento")
    def abastecimiento(self, request, uuid=None):
        """GET /api/v1/proyectos/{uuid}/abastecimiento/ -- matriz de abastecimiento: valor
        vendido vs costo a la fecha por item, con semaforo de margen."""
        return Response(AbastecimientoService.matriz(self.get_object()))

    @action(detail=True, methods=["get"], url_path="estado-compras")
    def estado_compras(self, request, uuid=None):
        """GET /api/v1/proyectos/{uuid}/estado-compras/ -- planeado vs ordenado vs recibido por
        solicitud de compra, con semaforo (sin solicitar -> facturado) y alerta de sobrecosto."""
        return Response(EstadoComprasProyectoService.calcular(self.get_object()))

    @action(detail=True, methods=["post"], url_path="abastecimiento/actualizar-item")
    def abastecimiento_actualizar_item(self, request, uuid=None):
        """POST .../abastecimiento/actualizar-item/ -- Body: {item_uuid, proveedor_id?, costo_planeado_fecha?}"""
        proyecto = self.get_object()
        item_uuid = request.data.get("item_uuid")
        if not item_uuid:
            raise ValidationError({"item_uuid": "Es obligatorio."})
        AbastecimientoService.actualizar_item(
            proyecto,
            item_uuid,
            (request.data if isinstance(request.data, dict) else request.data.dict()),
        )
        return Response(AbastecimientoService.matriz(proyecto))

    @action(detail=True, methods=["post"], url_path="generar-requisiciones")
    def generar_requisiciones(self, request, uuid=None):
        """POST .../generar-requisiciones/ -- Body: {items: [uuid, ...]}. Crea las solicitudes de compra de los items elegidos (una por proveedor sugerido)."""
        proyecto = self.get_object()
        creadas = AbastecimientoService.generar_requisiciones_desde_planeacion(
            proyecto,
            request.data.get("items") or [],
            usuario=PerfilCRUDService.perfil_de(request.user),
        )
        return Response(
            {
                "requisiciones": [
                    {"uuid": str(r.uuid), "numero_documento": r.numero_documento} for r in creadas
                ],
                "abastecimiento": AbastecimientoService.matriz(proyecto),
            },
            status=status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=["post"], url_path="cerrar-definitivamente")
    def cerrar_definitivamente(self, request, uuid=None):
        """POST .../cerrar-definitivamente/ -- Fase 4: exige Acta firmada, informe final y
        retroalimentacion; deja el proyecto CERRADO y de solo lectura."""
        proyecto = self.get_object()
        proyecto = cerrar_proyecto_definitivamente(
            proyecto, usuario=PerfilCRUDService.perfil_de(request.user)
        )
        return Response(ProyectoDetailSerializer(proyecto).data)

    @action(detail=True, methods=["get"], url_path="facturas-venta/disponibles")
    def facturas_venta_disponibles(self, request, uuid=None):
        """
        GET /api/v1/proyectos/{uuid}/facturas-venta/disponibles/?search= --
        buscador server-side (Seccion 40 del plan) de Facturas VENTA+
        ACEPTADA aun no vinculadas a este proyecto.
        """
        proyecto = self.get_object()
        search = request.query_params.get("search", "")
        facturas = ProyectoFacturaVentaService.buscar_disponibles(proyecto=proyecto, search=search)
        return Response(
            [
                {
                    "uuid": str(f.uuid),
                    "numero": f.numero,
                    "tipo": f.tipo,
                    "cliente": f.receptor_razon_social,
                    "nit": f.receptor_nit,
                    "subtotal": str(f.subtotal),
                    "total": str(f.total),
                    "fecha_emision": f.fecha_emision.isoformat() if f.fecha_emision else None,
                }
                for f in facturas
            ]
        )

    @action(detail=True, methods=["post"], url_path="facturas-venta/vincular")
    def facturas_venta_vincular(self, request, uuid=None):
        """POST /api/v1/proyectos/{uuid}/facturas-venta/vincular/ -- Body: { "factura_uuid": "..." }"""
        proyecto = self.get_object()
        usuario = PerfilCRUDService.perfil_de(request.user)
        ok, result, status_code = ProyectoFacturaVentaService.vincular_factura(
            proyecto=proyecto,
            factura_uuid=request.data.get("factura_uuid"),
            usuario=usuario,
        )
        if not ok:
            return Response(result, status=status_code)
        return Response(
            ProyectoInicioResumenService.calcular_resumen(proyecto)["facturas_venta"],
            status=status_code,
        )

    @action(detail=True, methods=["post"], url_path="facturas-venta/desvincular")
    def facturas_venta_desvincular(self, request, uuid=None):
        """POST /api/v1/proyectos/{uuid}/facturas-venta/desvincular/ -- Body: { "factura_uuid": "..." }"""
        proyecto = self.get_object()
        ok, result, status_code = ProyectoFacturaVentaService.desvincular_factura(
            proyecto=proyecto, factura_uuid=request.data.get("factura_uuid")
        )
        if not ok:
            return Response(result, status=status_code)
        return Response(
            ProyectoInicioResumenService.calcular_resumen(proyecto)["facturas_venta"],
            status=status_code,
        )

    @action(detail=True, methods=["post"], url_path="enviar-aprobacion")
    def enviar_aprobacion_inicio(self, request, uuid=None):
        """
        POST /api/v1/proyectos/{uuid}/enviar-aprobacion/ -- Seccion 30 del
        plan: usuario envia el conjunto economico de Inicio a revision
        administrativa (crea una SolicitudAprobacion PENDIENTE via el motor
        generico de apps.approvals).
        """
        proyecto = self.get_object()
        usuario = PerfilCRUDService.perfil_de(request.user)
        ok, result, status_code = ProyectoInicioAprobacionService.enviar_aprobacion(
            proyecto=proyecto, usuario=usuario
        )
        if not ok:
            return Response(result, status=status_code)
        return Response(
            {"detail": "Inicio enviado a aprobacion administrativa.", "estado": result.estado},
            status=status_code,
        )

    @action(detail=True, methods=["post"], url_path="aprobar-inicio")
    def aprobar_inicio(self, request, uuid=None):
        """
        POST /api/v1/proyectos/{uuid}/aprobar-inicio/ -- Seccion 55/56 del
        plan: accion de dominio dedicada (nunca PATCH generico). Solo ADMIN
        (via `IsAdminOrReadOnly` ya heredado por este ViewSet).
        """
        proyecto = self.get_object()
        usuario = PerfilCRUDService.perfil_de(request.user)
        ok, result, status_code = ProyectoInicioAprobacionService.aprobar(
            proyecto=proyecto,
            usuario=usuario,
            observacion=request.data.get("observacion", ""),
        )
        if not ok:
            return Response(result, status=status_code)
        return Response(
            {"detail": "Inicio del proyecto aprobado. Planeacion desbloqueada."}, status=status_code
        )

    @action(detail=True, methods=["post"], url_path="rechazar-inicio")
    def rechazar_inicio(self, request, uuid=None):
        """POST /api/v1/proyectos/{uuid}/rechazar-inicio/ -- Body: { "motivo": "..." } (requerido, Seccion 31)."""
        proyecto = self.get_object()
        usuario = PerfilCRUDService.perfil_de(request.user)
        ok, result, status_code = ProyectoInicioAprobacionService.rechazar(
            proyecto=proyecto,
            usuario=usuario,
            motivo=request.data.get("motivo", ""),
        )
        if not ok:
            return Response(result, status=status_code)
        return Response({"detail": "Inicio del proyecto rechazado."}, status=status_code)

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="gestor-offcanvas",
    )
    def gestor_offcanvas(self, request):
        """
        [FSD v3.5] Devuelve el HTML del formulario local de la app Proyectos.
        """
        proyecto = None
        id_instancia = request.query_params.get("uuid")

        if id_instancia:
            proyecto = get_object_or_404(self.get_queryset(), uuid=id_instancia)

        historial_prefill = None
        historial_uuid = request.query_params.get("historial_uuid")
        if historial_uuid and not proyecto:
            try:
                if _HistorialServicio is None:
                    raise ImportError
                historial_prefill = _HistorialServicio.objects.select_related("servicio").get(
                    uuid=historial_uuid
                )
            except Exception:
                pass

        clientes = []
        try:
            if _ClienteProyecto is None:
                raise ImportError
            clientes = (
                _ClienteProyecto.objects.filter(activo=True)
                .only("id", "razon_social", "numero_documento")
                .order_by("razon_social")[:100]
            )
        except ImportError:
            pass

        empleados = []
        try:
            if _EmpleadoSelector is None:
                raise ImportError
            empleados = _EmpleadoSelector.get_empleados_activos()[:100]
        except ImportError:
            pass

        proveedores = []
        try:
            if _ProveedorProyecto is None:
                raise ImportError
            proveedores = (
                _ProveedorProyecto.objects.filter(activo=True)
                .only("id", "razon_social", "numero_documento")
                .order_by("razon_social")[:100]
            )
        except ImportError:
            pass

        facturas_raw = []
        try:
            if _FacturaInterAppAPI is None:
                raise ImportError
            # Asociar una factura al proyecto solo admite facturas de VENTA ACEPTADAS (aprobadas):
            # nunca compras ni ventas todavia provisionales (2026-11-15). Mismo criterio que el
            # buscador moderno de Fase 1 (ProyectoFacturaVentaService.buscar_disponibles).
            facturas_raw = list(
                _FacturaInterAppAPI.list_all()
                .filter(naturaleza="VENTA", estado="ACEPTADA")
                .order_by("-fecha_emision")[:200]
            )
        except Exception:
            pass

        # Construir mapa cotizacion_uuid -> datos enriquecidos (single IN query, Zero-Waste)
        cotizaciones_map = {}
        uuids_cot = [str(f.cotizacion_uuid) for f in facturas_raw if f.cotizacion_uuid]
        if uuids_cot:
            try:
                cots = (
                    _CotizacionProyecto.objects.filter(uuid__in=uuids_cot)
                    .select_related("cliente")
                    .only(
                        "uuid",
                        "estado",
                        "total_con_impuestos",
                        "fecha_emision",
                        "fecha_vencimiento",
                        "cliente__razon_social",
                    )
                )
                cotizaciones_map = {
                    str(c.uuid): {
                        "estado": c.estado,
                        "total": float(c.total_con_impuestos or 0),
                        "cliente": c.cliente.razon_social if c.cliente else "",
                        "fecha_emision": c.fecha_emision.isoformat() if c.fecha_emision else "",
                        "fecha_vencimiento": c.fecha_vencimiento.isoformat()
                        if c.fecha_vencimiento
                        else "",
                    }
                    for c in cots
                }
            except Exception:
                pass

        # Enriquecer facturas como lista de dicts con datos de cotizacion embebidos
        facturas = []
        for f in facturas_raw:
            uuid_key = str(f.cotizacion_uuid) if f.cotizacion_uuid else ""
            cot = cotizaciones_map.get(uuid_key, {})
            facturas.append(
                {
                    "id": f.id,
                    "numero": f.numero,
                    "receptor_razon_social": getattr(f, "receptor_razon_social", "") or "",
                    "cotizacion_uuid": str(f.cotizacion_uuid) if f.cotizacion_uuid else "",
                    "cotizacion_numero": f.cotizacion_numero or "",
                    "cot_estado": cot.get("estado", ""),
                    "cot_total": cot.get("total", ""),
                    "cot_cliente": cot.get("cliente", ""),
                    "cot_fecha_emision": cot.get("fecha_emision", ""),
                    "cot_fecha_vencimiento": cot.get("fecha_vencimiento", ""),
                }
            )

        context = {
            "proyecto": proyecto,
            "clientes": clientes,
            "empleados": empleados,
            "proveedores": proveedores,
            "facturas": facturas,
            "tipos_servicio": Proyecto.TIPO_SERVICIO,
            "fases": Proyecto.FASES,
            "estados_tarea": Proyecto.ESTADO_TAREA,
            "historial_prefill": historial_prefill,
            "alc_receptores": catalogos_alcance.RECEPTOR_TIPOS,
            "alc_tipos_trabajo": catalogos_alcance.TIPOS_TRABAJO,
            "alc_modalidades": catalogos_alcance.MODALIDADES_TRABAJO,
            "alc_permisos": catalogos_alcance.PERMISOS_ESPECIALES,
            "alc_dias": catalogos_alcance.DIAS_SEMANA,
            "alcance_versiones": list(proyecto.versiones_alcance.all()[:20]) if proyecto else [],
        }

        # [v3.5] Ruta local FSD
        return Response(context, template_name="proyectos/offcanvas_form.html")

    @action(detail=False, methods=["post"], url_path="vincular-proyecto")
    def vincular_proyecto(self, request):
        """
        [v3.9.7] Vincula un proyecto recien creado con un registro de HistorialServicio.
        Body: { "proyecto_uuid": "...", "historial_uuid": "..." }
        """
        proyecto_uuid = request.data.get("proyecto_uuid")
        historial_uuid = request.data.get("historial_uuid")

        if not proyecto_uuid or not historial_uuid:
            return Response(
                {"detail": 'Los campos "proyecto_uuid" y "historial_uuid" son obligatorios.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Buscar proyecto para validar que exista (DSV)
        proyecto = self.proyecto_detail_selector(uuid=proyecto_uuid)
        if not proyecto:
            raise NotFound("Proyecto no encontrado.")

        # Buscar HistorialServicio en inventario
        historial = get_object_or_404(_HistorialServicio, uuid=historial_uuid)

        # Establecer la referencia suave
        historial.proyecto_uuid = proyecto.uuid
        historial.proyecto_nombre = proyecto.nombre
        historial.save()

        return Response({"status": "vinculado_exitosamente"})


def _proyecto_de_entrada(serializer):
    """Proyecto padre de un sub-recurso al crearlo (campo `proyecto_uuid` del serializer).

    Antes se leia de request.data sin declararlo: Swagger no lo documentaba y si
    faltaba la API respondia 404 "No Proyecto matches" en vez de un 400 del campo.
    """
    proyecto_uuid = serializer.validated_data.pop("proyecto_uuid", None)
    if not proyecto_uuid:
        raise ValidationError({"proyecto_uuid": ["Este campo es requerido."]})
    return get_object_or_404(Proyecto.objects.all(), uuid=proyecto_uuid)


class ItemPresupuestoViewSet(ServiceErrorMixin, BaseModelViewSet):
    """
    ViewSet para items de presupuesto planeado (v3.5.2).

    Endpoints:
    - GET    /api/v1/proyectos/items-presupuesto/?proyecto_uuid=<uuid>
    - POST   /api/v1/proyectos/items-presupuesto/
    - PATCH  /api/v1/proyectos/items-presupuesto/<uuid>/
    - DELETE /api/v1/proyectos/items-presupuesto/<uuid>/
    """

    serializer_class = ItemPresupuestoSerializer
    queryset = ItemPresupuestoProyecto.objects.none()
    permission_classes = [IsAdminOrReadOnly]
    # WARNING: [ARQ-A1] lookup_field='uuid' se hereda de BaseModelViewSet -- no
    # redeclarar con 'id' (exponia la PK entera en la URL, AGENTS.md §25.1).

    def get_queryset(self):
        """Filtrado por proyecto_uuid."""
        qs = ItemPresupuestoProyecto.objects.all()

        proyecto_uuid = self.request.query_params.get("proyecto_uuid")
        if proyecto_uuid:
            qs = qs.filter(proyecto__uuid=proyecto_uuid)

        return qs.only(*PRESUPUESTO_ITEM_FIELDS)

    def perform_create(self, serializer):
        """
        Crea un nuevo item de presupuesto.
        Delegacion al service para validacion y calculo.
        """
        proyecto = _proyecto_de_entrada(serializer)

        serializer.instance = PresupuestoBusinessService.crear_item(
            proyecto=proyecto, data=serializer.validated_data
        )

    def perform_update(self, serializer):
        """
        Actualiza un item de presupuesto.
        Delegacion al service para validacion y calculo.

        [FIX] `serializer.instance` debe reasignarse al objeto que devuelve
        el service -- sin esto, `UpdateModelMixin.update()` (DRF) responde
        con `serializer.data` del `instance` ORIGINAL que el propio DRF ya
        habia obtenido ANTES de llamar a este metodo (antes de la
        mutacion), mientras el service actualiza una instancia DISTINTA
        obtenida con un `self.get_object()` propio. El cambio SI quedaba
        persistido en BD (dos consultas al mismo registro, ambas validas),
        pero el cliente HTTP recibia la version vieja en la respuesta --
        confirmado en vivo al verificar que PATCH sobre un item de
        presupuesto reflejara el cambio (PLAN_PROYECTOS_FASE_2_COTIZACION_
        RECURSOS_PRESUPUESTO, verificacion post-implementacion).
        """
        serializer.validated_data.pop("proyecto_uuid", None)  # el padre no cambia
        serializer.instance = PresupuestoBusinessService.actualizar_item(
            item=self.get_object(), data=serializer.validated_data
        )

    def perform_destroy(self, instance):
        """
        Elimina un item de presupuesto.
        Delegacion al service para recalculo de proyecto padre.
        """
        PresupuestoBusinessService.eliminar_item(instance)


class CotizacionCostoProyectoViewSet(ServiceErrorMixin, BaseModelViewSet):
    """
    Cotizaciones de Costo de Fase 1 (PLAN_AJUSTE_CICLO_PROYECTOS_FASE_1_
    VIABILIDAD_APROBACION, Secciones 15-19).

    Endpoints:
    - GET    /api/v1/proyectos/cotizaciones-costos/?proyecto_uuid=<uuid>&categoria=<cat>
    - POST   /api/v1/proyectos/cotizaciones-costos/
    - PATCH  /api/v1/proyectos/cotizaciones-costos/<uuid>/
    - DELETE /api/v1/proyectos/cotizaciones-costos/<uuid>/  (baja logica, activo=False)
    """

    serializer_class = CotizacionCostoProyectoSerializer
    queryset = CotizacionCostoProyecto.objects.none()
    permission_classes = [IsAdminOrReadOnly]
    # WARNING: [ARQ-A1] lookup_field='uuid' se hereda de BaseModelViewSet.

    def get_queryset(self):
        qs = CotizacionCostoProyecto.objects.filter(activo=True)

        proyecto_uuid = self.request.query_params.get("proyecto_uuid")
        if proyecto_uuid:
            qs = qs.filter(proyecto__uuid=proyecto_uuid)

        categoria = self.request.query_params.get("categoria")
        if categoria:
            qs = qs.filter(categoria=categoria)

        return qs.only(*COTIZACION_COSTO_FIELDS)

    def perform_create(self, serializer):
        proyecto = _proyecto_de_entrada(serializer)

        serializer.instance = CotizacionCostoProyectoService.crear(
            proyecto=proyecto, data=serializer.validated_data
        )

    def perform_update(self, serializer):
        serializer.validated_data.pop("proyecto_uuid", None)  # el padre no cambia
        serializer.instance = CotizacionCostoProyectoService.actualizar(
            item=self.get_object(), data=serializer.validated_data
        )

    def perform_destroy(self, instance):
        CotizacionCostoProyectoService.eliminar(item=instance)


class InversionProyectoInicioViewSet(ServiceErrorMixin, BaseModelViewSet):
    """
    Inversiones Reales de Fase 1 (PLAN_AJUSTE_CICLO_PROYECTOS_FASE_1_
    VIABILIDAD_APROBACION, Secciones 20-22).

    Endpoints:
    - GET    /api/v1/proyectos/inversiones-inicio/?proyecto_uuid=<uuid>&categoria=<cat>
    - POST   /api/v1/proyectos/inversiones-inicio/
    - PATCH  /api/v1/proyectos/inversiones-inicio/<uuid>/
    - DELETE /api/v1/proyectos/inversiones-inicio/<uuid>/  (baja logica, activo=False)
    """

    serializer_class = InversionProyectoInicioSerializer
    queryset = InversionProyectoInicio.objects.none()
    permission_classes = [IsAdminOrReadOnly]

    def get_queryset(self):
        qs = InversionProyectoInicio.objects.filter(activo=True)

        proyecto_uuid = self.request.query_params.get("proyecto_uuid")
        if proyecto_uuid:
            qs = qs.filter(proyecto__uuid=proyecto_uuid)

        categoria = self.request.query_params.get("categoria")
        if categoria:
            qs = qs.filter(categoria=categoria)

        return qs.only(*INVERSION_INICIO_FIELDS)

    def perform_create(self, serializer):
        proyecto = _proyecto_de_entrada(serializer)

        serializer.instance = InversionProyectoInicioService.crear(
            proyecto=proyecto, data=serializer.validated_data
        )

    def perform_update(self, serializer):
        serializer.validated_data.pop("proyecto_uuid", None)  # el padre no cambia
        serializer.instance = InversionProyectoInicioService.actualizar(
            item=self.get_object(), data=serializer.validated_data
        )

    def perform_destroy(self, instance):
        InversionProyectoInicioService.eliminar(item=instance)


class TareaDiariaViewSet(ServiceErrorMixin, BaseModelViewSet):
    """
    ViewSet para tareas diarias (v3.5.3).

    Endpoints:
    - GET    /api/v1/proyectos/tareas-diarias/?proyecto_uuid=<uuid>
    - POST   /api/v1/proyectos/tareas-diarias/
    - PATCH  /api/v1/proyectos/tareas-diarias/<uuid>/
    - DELETE /api/v1/proyectos/tareas-diarias/<uuid>/
    - POST   /api/v1/proyectos/tareas-diarias/<uuid>/cambiar-estado/

    """

    serializer_class = TareaDiariaSerializer
    queryset = TareaDiariaProyecto.objects.none()
    permission_classes = [IsAdminOrReadOnly]
    # WARNING: [ARQ-A1] lookup_field='uuid' se hereda de BaseModelViewSet -- no
    # redeclarar con 'id' (exponia la PK entera en la URL, AGENTS.md §25.1).

    def get_queryset(self):
        """Filtrado por proyecto_uuid y rango de fechas."""
        qs = TareaDiariaProyecto.objects.all()

        proyecto_uuid = self.request.query_params.get("proyecto_uuid")
        if proyecto_uuid:
            qs = qs.filter(proyecto__uuid=proyecto_uuid)

        fecha_inicio = self.request.query_params.get("fecha_inicio")
        if fecha_inicio:
            qs = qs.filter(fecha_inicio__gte=fecha_inicio)

        fecha_fin = self.request.query_params.get("fecha_fin")
        if fecha_fin:
            qs = qs.filter(fecha_fin__lte=fecha_fin)

        return qs.only(*TAREA_FIELDS)

    def perform_create(self, serializer):
        """
        Crea una nueva tarea diaria.
        Delegacion al service para validaciones y calculos.
        """
        proyecto = _proyecto_de_entrada(serializer)

        serializer.instance = TareasDiariasBusinessService.crear_tarea(
            proyecto=proyecto,
            fecha_inicio=serializer.validated_data["fecha_inicio"],
            fecha_fin=serializer.validated_data["fecha_fin"],
            titulo=serializer.validated_data["titulo"],
            descripcion=serializer.validated_data.get("descripcion", ""),
            prioridad=serializer.validated_data.get("prioridad", "NORMAL"),
            asignado_a=serializer.validated_data.get("asignado_a", ""),
            avance=serializer.validated_data.get("avance"),
            bloqueos=serializer.validated_data.get("bloqueos", ""),
            incidencias=serializer.validated_data.get("incidencias", ""),
            es_solicitud_especial=serializer.validated_data.get("es_solicitud_especial", False),
            detalle_solicitud=serializer.validated_data.get("detalle_solicitud", ""),
        )

    def perform_update(self, serializer):
        """
        Actualiza una tarea diaria.
        Delegacion al service para validaciones.

        [FIX] `serializer.instance` debe reasignarse al objeto que devuelve
        el service -- mismo patron que ItemPresupuestoViewSet.update(), sin
        esto el cliente HTTP recibia la version vieja en la respuesta aunque
        el cambio si quedaba persistido en BD.
        """
        serializer.validated_data.pop("proyecto_uuid", None)  # el padre no cambia
        serializer.instance = TareasDiariasBusinessService.actualizar_tarea(
            tarea=self.get_object(), data=serializer.validated_data
        )

    def perform_destroy(self, instance):
        """
        Elimina una tarea diaria.
        Delegacion al service para validaciones.
        """
        TareasDiariasBusinessService.eliminar_tarea(instance)

    @action(detail=True, methods=["post"], url_path="cambiar-estado")
    def cambiar_estado(self, request, uuid=None):
        """
        POST /api/v1/proyectos/tareas-diarias/<uuid>/cambiar-estado/
        Cambia el estado de una tarea (PENDIENTE -> EN_PROCESO -> COMPLETADA, etc).

        Body: { "nuevo_estado": "EN_PROCESO" | "COMPLETADA" | "CANCELADA" }
        """
        tarea = self.get_object()
        nuevo_estado = request.data.get("nuevo_estado")

        if not nuevo_estado or not isinstance(nuevo_estado, str):
            return Response(
                {"detail": 'El campo "nuevo_estado" es requerido.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            TareasDiariasBusinessService.cambiar_estado_tarea(tarea, nuevo_estado)
            serializer = self.get_serializer(tarea)
            return Response(serializer.data)
        except ValidationError as e:
            return Response(
                {"detail": str(e.detail) if hasattr(e, "detail") else str(e)},
                status=status.HTTP_400_BAD_REQUEST,
            )


class TareaCortaViewSet(TareaCortaServiceMixin, ServiceErrorMixin, BaseModelViewSet):
    """
    ViewSet para Tareas Cortas v3.10.0.

    Endpoints:
    - GET    /api/v1/proyectos/tareas-cortas/?empleado_uuid=<uuid>
    - GET    /api/v1/proyectos/tareas-cortas/<uuid>/
    - POST   /api/v1/proyectos/tareas-cortas/
    - PATCH  /api/v1/proyectos/tareas-cortas/<uuid>/
    - DELETE /api/v1/proyectos/tareas-cortas/<uuid>/
    - POST   /api/v1/proyectos/tareas-cortas/<uuid>/cambiar-estado/

    """

    serializer_class = TareaCortaSerializer
    queryset = TareaCorta.objects.none()
    permission_classes = [IsAdminOrReadOnly]
    lookup_value_regex = "[0-9a-f-]{36}"

    def get_queryset(self):
        return self.get_qs_list()

    def get_object(self):
        uuid = self.kwargs.get("uuid")
        obj = TareaCortaSelector.get_tarea_corta(uuid)
        if not obj:
            raise NotFound("Tarea corta no encontrada.")
        return obj

    def perform_create(self, serializer):
        cliente = serializer.validated_data.pop("cliente", None)
        empleado = serializer.validated_data.pop("empleado", None)
        serializer.instance = TareasCortasBusinessService.crear_tarea_corta(
            cliente=cliente,
            empleado=empleado,
            fecha_inicio=serializer.validated_data["fecha_inicio"],
            fecha_fin=serializer.validated_data["fecha_fin"],
            titulo=serializer.validated_data["titulo"],
            descripcion=serializer.validated_data.get("descripcion", ""),
            prioridad=serializer.validated_data.get("prioridad", "NORMAL"),
            notas_progreso=serializer.validated_data.get("notas_progreso", ""),
        )

    def perform_update(self, serializer):
        """
        [FIX] `serializer.instance` debe reasignarse al objeto que devuelve
        el service -- mismo patron que ItemPresupuestoViewSet.update(), sin
        esto el cliente HTTP recibia la version vieja en la respuesta aunque
        el cambio si quedaba persistido en BD.
        """
        serializer.instance = TareasCortasBusinessService.actualizar_tarea_corta(
            tarea_corta=self.get_object(), data=serializer.validated_data
        )

    def perform_destroy(self, instance):
        TareasCortasBusinessService.eliminar_tarea_corta(instance)

    @action(detail=True, methods=["post"], url_path="cambiar-estado")
    def cambiar_estado(self, request, uuid=None):
        """
        POST /api/v1/proyectos/tareas-cortas/<uuid>/cambiar-estado/
        Cambia el estado de una tarea corta.

        Body: { "nuevo_estado": "EN_PROCESO" | "COMPLETADA" | "CANCELADA" }
        """
        tarea = self.get_object()
        nuevo_estado = request.data.get("nuevo_estado")

        if not nuevo_estado or not isinstance(nuevo_estado, str):
            return Response(
                {"detail": 'El campo "nuevo_estado" es requerido.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            TareasCortasBusinessService.cambiar_estado_tarea_corta(tarea, nuevo_estado)
            serializer = self.get_serializer(tarea)
            return Response(serializer.data)
        except ValidationError as e:
            return Response(
                {"detail": str(e.detail) if hasattr(e, "detail") else str(e)},
                status=status.HTTP_400_BAD_REQUEST,
            )
