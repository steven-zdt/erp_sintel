"""
Selectors para Proyectos v3.5 - Zero Waste Queries

WARNING: SINTEL v3.5: Capa de Lectura Optimizada
- SSoT: Centralizacion de campos (LIST_FIELDS, DETAIL_FIELDS)
- Performance: Uso estricto de .only() y select_related/prefetch_related
"""

from django.db import models
from django.db.models import Avg, Count, OuterRef, Q, Subquery, Sum

from apps.core.ejercicios import aplicar_ejercicio_solapado

from ..models import CotizacionCostoProyecto, InversionProyectoInicio, Proyecto, TareaCorta

try:
    from apps.empleados.models import Empleado as _Empleado
except ImportError:
    _Empleado = None

# ==============================================================================
# SSoT: CAMPOS CANONICOS (Zero Waste)
# ==============================================================================
LIST_FIELDS = [
    "id",
    "uuid",
    "codigo",
    "nombre",
    "tipo_servicio",
    "descripcion",
    "fase_actual",
    "estado_tarea",
    "fecha_inicio",
    "fecha_fin_estimada",
    "cliente_id",
    "cliente_nombre",
    "responsable_actual_id",
    "responsable_actual_nombre",
    "proveedor_id",
    "proveedor_nombre",
    "supervisor_id",
    "supervisor_nombre",
    "valor_contrato_proyectado",
    "costo_mano_obra_real",
    "costo_materiales_real",
    "utilidad_estimada",
    "margen_rentabilidad",
    "costo_planeado_total",
    "utilidad_planeada",
    "margen_planeado",
    "porcentaje_avance",
    "fecha_cierre_real",
    "factura_costo_id",
    "factura_costo_numero",
    "servicio_asociado_id",
    "sede_id",  # sede_id = FK id, valido en ambos contextos
    "created_at",
    "updated_at",
]

# Traversals ORM SOLO para .only(); nunca en Meta.fields.
_SEDE_LIST_TRAVERSALS = ("sede__nombre",)

# Auditoria tablas 2026-09-18: select_related('factura_costo') sin nombrar
# NINGUN campo suyo en .only() no causa N+1 (verificado con
# test_qs_list_n1_factura_costo.py: Django no aplica deferred loading a un
# modelo select_related si .only() no lo menciona -- carga TODAS sus columnas
# via el JOIN), pero si sobre-selecciona columnas de Factura que nadie usa
# aqui. ProyectoTable.render_documentos() solo lee
# record.factura_costo.cotizacion_numero -- se nombra explicitamente para
# respetar el criterio "Zero Waste" de .only() ya usado en el resto del
# selector, no porque hubiera un bug de N+1 real.
_FACTURA_COSTO_LIST_TRAVERSALS = ("factura_costo__cotizacion_numero",)

DETAIL_FIELDS = LIST_FIELDS + [
    "responsable_comercial_id",
    "responsable_comercial_nombre",
    "responsable_tecnico_id",
    "responsable_tecnico_nombre",
    "responsable_operativo_id",
    "responsable_operativo_nombre",
    "responsable_administrativo_id",
    "responsable_administrativo_nombre",
    "descripcion",
    "factura_ref",
    "contrato_archivo",
    "acta_inicio_archivo",
    "cronograma_archivo",
    "acta_entrega_archivo",
    "informe_final_archivo",
    "cotizacion_id",
]

_SEDE_DETAIL_TRAVERSALS = ("sede__nombre", "sede__uuid")

# PLAN_PROYECTOS_FASE_2_COTIZACION_RECURSOS_PRESUPUESTO: campos minimos para
# que ProyectoDetailSerializer.get_cotizacion*() (campos ligeros, no el
# resumen de recursos -- ese hace su propia consulta con .only() propio en
# ProyectoCotizacionPlaneacionService.obtener_resumen_cotizacion()) no
# dispare carga diferida sobre el select_related('cotizacion') de arriba.
_COTIZACION_DETAIL_TRAVERSALS = (
    "cotizacion__uuid",
    "cotizacion__numero_cotizacion",
    "cotizacion__estado",
    "cotizacion__fecha_emision",
)

TAREA_CORTA_FIELDS = [
    "id",
    "uuid",
    "cliente_id",
    "empleado_id",
    "fecha_inicio",
    "fecha_fin",
    "titulo",
    "descripcion",
    "estado",
    "prioridad",
    "notas_progreso",
    "created_at",
    "updated_at",
]


def qs_list(search=None, fase=None, sede_ids=None):
    """
    QuerySet optimizado para listados. Usa .only() para Zero Waste.

    [OSF Fase F7] `sede_ids=None` (default) no restringe por sede -
    comportamiento identico al de antes de esta fase. El 100% de los
    Proyecto reales tiene sede=NULL hoy (verificado empiricamente, el campo
    era puramente informativo, DT-SEDE) - un registro sin sede queda
    visible para todos los alcances (filtro NULL-safe), para no ocultar
    datos existentes al activar el filtrado.
    """
    qs = (
        aplicar_ejercicio_solapado(
            Proyecto.objects.all(),
            "fecha_inicio",
            "fecha_cierre_real",
            fin_alterno="fecha_fin_estimada",
            respaldo_inicio="created_at",
        )
        .select_related("factura_costo", "servicio_asociado", "sede")
        .only(
            *LIST_FIELDS,
            *_SEDE_LIST_TRAVERSALS,
            *_FACTURA_COSTO_LIST_TRAVERSALS,
        )
    )

    if sede_ids is not None:
        qs = qs.filter(Q(sede_id__isnull=True) | Q(sede_id__in=sede_ids))

    if _Empleado is not None:
        responsable_uuid = _Empleado.objects.filter(id=OuterRef("responsable_actual_id")).values(
            "uuid"
        )[:1]
        qs = qs.annotate(responsable_empleado_uuid=Subquery(responsable_uuid))

    if search:
        qs = qs.filter(
            models.Q(nombre__icontains=search)
            | models.Q(codigo__icontains=search)
            | models.Q(cliente_nombre__icontains=search)
            | models.Q(responsable_actual_nombre__icontains=search)
        )

    if fase:
        qs = qs.filter(fase_actual=fase)

    return qs.order_by("-updated_at")


def kpis_list(search=None, fase=None):
    """
    Agregacion server-side de los KPIs del listado de Proyectos (Fase 5-BIS).
    Reemplaza el calculo client-side que antes hacia proyectos_list.js sobre
    las filas cargadas en Tabulator (dataLoaded/dataFiltered) -- con la tabla
    paginada server-side, las filas visibles ya no son el universo completo,
    asi que los KPIs se calculan aqui con una sola query de agregacion sobre
    el mismo queryset filtrado (search + fase) que ve la tabla.
    """
    qs = Proyecto.objects.all()

    if search:
        qs = qs.filter(
            models.Q(nombre__icontains=search)
            | models.Q(codigo__icontains=search)
            | models.Q(cliente_nombre__icontains=search)
            | models.Q(responsable_actual_nombre__icontains=search)
        )

    if fase:
        qs = qs.filter(fase_actual=fase)

    agg = qs.aggregate(
        total=Count("id"),
        ejecucion=Count("id", filter=Q(estado_tarea="EN_PROCESO")),
        completados=Count("id", filter=Q(estado_tarea="COMPLETADO")),
        pendientes=Count("id", filter=Q(estado_tarea="PENDIENTE")),
        cartera=Sum("valor_contrato_proyectado"),
        avance_prom=Avg("porcentaje_avance"),
    )
    agg["cartera"] = agg["cartera"] or 0
    agg["avance_prom"] = round(agg["avance_prom"] or 0)
    return agg


def qs_detail(uuid, sede_ids=None):
    """
    QuerySet de detalle con relaciones prefetch. Retorna None si no existe
    (el ViewSet lanza NotFound al recibir None).
    Filtra por uuid (no pk) para cumplir M-001 del Roadmap M3.
    v3.5.2: Agregado prefetch_related('items_presupuesto') para Zero Waste.

    [OSF Fase F13] `sede_ids=None` (default) no restringe - mismo criterio
    NULL-safe de F7 (qs_list). Antes de esta fase, `ProyectoViewSet.get_object()`
    (retrieve/update/partial_update/destroy y las acciones que reusan
    get_object() internamente) no filtraba por sede - mismo gap que
    F11/F13(gastos/cotizaciones/inventario) encontraron y corrigieron.
    """
    qs = (
        Proyecto.objects.filter(uuid=uuid)
        .select_related("factura_costo", "servicio_asociado", "sede", "cotizacion")
        .only(
            *DETAIL_FIELDS,
            *_SEDE_DETAIL_TRAVERSALS,
            *_COTIZACION_DETAIL_TRAVERSALS,
        )
        .prefetch_related("equipo_trabajo", "pedidos", "pedidos__items", "items_presupuesto")
    )
    if sede_ids is not None:
        qs = qs.filter(Q(sede_id__isnull=True) | Q(sede_id__in=sede_ids))
    return qs.first()


class TareaCortaSelector:
    """
    Queries de lectura optimizadas para TareaCorta con .only() para Zero Waste.
    """

    @staticmethod
    def qs_por_empleado(
        empleado_uuid=None, fecha_inicio=None, fecha_fin=None, estado=None, search=None
    ):
        """
        QuerySet de tareas cortas filtradas por empleado.
        Filtros de fecha: busca tareas cuyo periodo intersecta con [fecha_inicio, fecha_fin].
        """
        qs = (
            TareaCorta.objects.all()
            .select_related("cliente", "empleado")
            .only(
                *TAREA_CORTA_FIELDS,
                "cliente__id",
                "cliente__uuid",
                "cliente__razon_social",
                "cliente__numero_documento",
                "cliente__nombre_comercial",
                "empleado__id",
                "empleado__uuid",
                "empleado__primer_nombre",
                "empleado__primer_apellido",
                "empleado__numero_documento",
                "empleado__email",
            )
        )

        if empleado_uuid:
            qs = qs.filter(empleado__uuid=empleado_uuid)

        if fecha_inicio:
            qs = qs.filter(fecha_fin__gte=fecha_inicio)
        if fecha_fin:
            qs = qs.filter(fecha_inicio__lte=fecha_fin)

        if estado:
            qs = qs.filter(estado=estado)

        if search:
            qs = qs.filter(
                Q(titulo__icontains=search)
                | Q(descripcion__icontains=search)
                | Q(cliente__razon_social__icontains=search)
                | Q(empleado__primer_nombre__icontains=search)
                | Q(empleado__primer_apellido__icontains=search)
            )

        return qs.order_by("fecha_inicio", "created_at")

    @staticmethod
    def qs_resumen_empleado(empleado_uuid):
        """
        Agregacion de tareas cortas por estado para un empleado.
        """
        qs = TareaCorta.objects.filter(empleado__uuid=empleado_uuid)

        resumen = qs.values("estado").annotate(count=models.Count("id"))

        return {item["estado"]: item["count"] for item in resumen}

    @staticmethod
    def get_tarea_corta(tarea_uuid):
        """
        Obtiene una tarea corta individual por su UUID lookup.
        """
        try:
            return (
                TareaCorta.objects.filter(uuid=tarea_uuid)
                .select_related("cliente", "empleado")
                .only(
                    *TAREA_CORTA_FIELDS,
                    "cliente__id",
                    "cliente__uuid",
                    "cliente__razon_social",
                    "cliente__numero_documento",
                    "cliente__nombre_comercial",
                    "empleado__id",
                    "empleado__uuid",
                    "empleado__primer_nombre",
                    "empleado__primer_apellido",
                    "empleado__numero_documento",
                    "empleado__email",
                )
                .first()
            )
        except TareaCorta.DoesNotExist:
            return None


# PLAN_AJUSTE_CICLO_PROYECTOS_FASE_1_VIABILIDAD_APROBACION: campos .only()
# compartidos por Cotizacion de Costo e Inversion Real -- mismos campos
# base (uuid/categoria/descripcion/proveedor/fecha/valor/observaciones/
# activo), solo difieren en 1-2 campos propios de cada modelo.
COTIZACION_COSTO_FIELDS = [
    "id",
    "uuid",
    "proyecto_id",
    "categoria",
    "descripcion",
    "proveedor_id",
    "proveedor_nombre",
    "fecha",
    "numero_documento",
    "valor",
    "moneda",
    "archivo_pdf",
    "observaciones",
    "activo",
    "created_at",
    "updated_at",
]

INVERSION_INICIO_FIELDS = [
    "id",
    "uuid",
    "proyecto_id",
    "categoria",
    "descripcion",
    "fecha",
    "valor",
    "proveedor_id",
    "proveedor_nombre",
    "documento_referencia",
    "observaciones",
    "activo",
    "created_at",
    "updated_at",
]


class CotizacionCostoProyectoSelector:
    @staticmethod
    def get_by_proyecto(proyecto_uuid, categoria=None):
        qs = CotizacionCostoProyecto.objects.filter(proyecto__uuid=proyecto_uuid, activo=True).only(
            *COTIZACION_COSTO_FIELDS
        )
        if categoria:
            qs = qs.filter(categoria=categoria)
        return qs.order_by("categoria", "-created_at")

    @staticmethod
    def get_item(item_uuid):
        return (
            CotizacionCostoProyecto.objects.filter(uuid=item_uuid)
            .only(*COTIZACION_COSTO_FIELDS)
            .first()
        )


class InversionProyectoInicioSelector:
    @staticmethod
    def get_by_proyecto(proyecto_uuid, categoria=None):
        qs = InversionProyectoInicio.objects.filter(proyecto__uuid=proyecto_uuid, activo=True).only(
            *INVERSION_INICIO_FIELDS
        )
        if categoria:
            qs = qs.filter(categoria=categoria)
        return qs.order_by("categoria", "-created_at")

    @staticmethod
    def get_item(item_uuid):
        return (
            InversionProyectoInicio.objects.filter(uuid=item_uuid)
            .only(*INVERSION_INICIO_FIELDS)
            .first()
        )
