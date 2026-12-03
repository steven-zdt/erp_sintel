"""
Selectores de Gastos - Consultas GET optimizadas (read-only).

WARNING: SINTEL v2.61.4: Arquitectura Service Layer Modular.
- Este archivo contiene SOLO consultas de lectura optimizadas.
- Todas las funciones son @staticmethod.
- Usa .only() para cargar solo campos necesarios (Zero Waste).
"""

from django.db.models import Count, Max, Q, Sum

from apps.core.ejercicios import aplicar_ejercicio, fecha_referencia
from apps.gastos.models import DocumentoSoporte, ResolucionDIAN

# Cache de la resolucion vigente; ResolucionCRUDService la invalida al escribir.
RESOLUCION_VIGENTE_CACHE_KEY = "gastos:resolucion_vigente"

# ==============================================================================
# CONSTANTES SSoT - Campos para consultas optimizadas
# ==============================================================================

# Campos estrictamente necesarios para LISTAS (Tabulator)
# No GASTO_LIST_FIELDS needed, unified in DOCUMENTO

RESOLUCION_LIST_FIELDS = (
    "id",
    "uuid",
    "numero_resolucion",
    "prefijo",
    "vigente",
    "rango_desde",
    "rango_hasta",
    "fecha_resolucion",
    "fecha_inicio",
    "fecha_fin",
    "consecutivo",
)

DOCUMENTO_LIST_FIELDS = (
    "id",
    "uuid",
    "consecutivo",
    "subtotal",
    "fecha",
    "total",
    "categoria_contable",
    "descripcion",
    "activo",
    "anulado",
    "numero_documento_proveedor",
    "movimiento_inventario_uuid",
    "proyecto_uuid",  # GASTOS_PROYECTOS_01
    "facturable",  # PLAN_PROYECTOS_FASE_3_EJECUCION_TIEMPOS_GASTOS_NO_FACTURABLES
    "sede_id",
    "sede__nombre",  # DT-SEDE-01: KPI por sede
)

# Campos completos para DETALLE (formularios de edicion)
DOCUMENTO_DETAIL_FIELDS = (
    "id",
    "uuid",
    "consecutivo",
    "fecha",
    "total",
    "subtotal",
    "categoria_contable",
    "descripcion",
    "observaciones",
    "activo",
    "anulado",
    "numero_documento_proveedor",
    "resolucion_dian_id",
    "prefijo_conservado",
    "proveedor_id",
    "movimiento_inventario_uuid",
    "proyecto_uuid",  # GASTOS_PROYECTOS_01
    "facturable",  # PLAN_PROYECTOS_FASE_3_EJECUCION_TIEMPOS_GASTOS_NO_FACTURABLES
    "sede_id",
    "sede__uuid",
    "sede__nombre",  # DT-SEDE-01
    "created_at",
    "updated_at",
)

RESOLUCION_DETAIL_FIELDS = (
    "id",
    "uuid",
    "numero_resolucion",
    "prefijo",
    "vigente",
    "rango_desde",
    "rango_hasta",
    "fecha_resolucion",
    "fecha_inicio",
    "fecha_fin",
    "clave_tecnica",
    "created_at",
    "updated_at",
)


# ==============================================================================
# SELECTOR CLASSES - Organizadas por modelo
# ==============================================================================

# GastoSelector removed (Merged into DocumentoSelector)


class ResolucionSelector:
    """Read-only selectors para modelo ResolucionDIAN."""

    @staticmethod
    def get_list(search: str = None, solo_vigentes: bool = False):
        """QuerySet optimizado para LISTAR Resoluciones DIAN."""
        qs = (
            ResolucionDIAN.objects.all()
            .annotate(conteo_documentos=Count("documentos_soporte"))
            .only(*RESOLUCION_LIST_FIELDS)
        )

        if solo_vigentes:
            qs = qs.filter(vigente=True)

        if search:
            qs = qs.filter(Q(numero_resolucion__icontains=search) | Q(prefijo__icontains=search))

        return qs.order_by("-vigente", "-fecha_resolucion")

    @staticmethod
    def get_detail(resolucion_uuid=None):
        """QuerySet optimizado para DETALLE de ResolucionDIAN."""
        qs = ResolucionDIAN.objects.all().only(*RESOLUCION_DETAIL_FIELDS)

        if resolucion_uuid:
            return qs.filter(uuid=resolucion_uuid)
        return qs

    @staticmethod
    def get_vigente():
        """
        Obtiene la resolucion vigente (Optimizado con Cache).
        """
        from django.core.cache import cache

        cache_key = RESOLUCION_VIGENTE_CACHE_KEY
        resolucion = cache.get(cache_key)

        if resolucion is None:
            resolucion = ResolucionDIAN.objects.filter(vigente=True).first()
            if resolucion:
                cache.set(cache_key, resolucion, timeout=3600)

        return resolucion


class DocumentoSelector:
    """Read-only selectors para modelo DocumentoSoporte."""

    @staticmethod
    def get_list(resolucion_id: int = None, search: str = None, sede_ids=None):
        """
        QuerySet optimizado para LISTAR Documentos Soporte.

        [OSF Fase F7] `sede_ids=None` (default) no restringe por sede -
        comportamiento identico al de antes de esta fase. El 100% de los
        DocumentoSoporte reales tiene sede=NULL hoy (verificado
        empiricamente, el campo era puramente informativo, DT-SEDE-01) - un
        registro sin sede queda visible para todos los alcances (filtro
        NULL-safe), para no ocultar datos existentes al activar el filtrado.
        """
        qs = (
            aplicar_ejercicio(DocumentoSoporte.objects.all(), "fecha")
            .select_related("resolucion_dian", "proveedor")
            .only(
                *DOCUMENTO_LIST_FIELDS,
                "resolucion_dian_id",
                "resolucion_dian__prefijo",
                "resolucion_dian__consecutivo",
                "proveedor__razon_social",
                "proveedor_id",
            )
        )

        if sede_ids is not None:
            qs = qs.filter(Q(sede_id__isnull=True) | Q(sede_id__in=sede_ids))

        if resolucion_id:
            qs = qs.filter(resolucion_dian_id=resolucion_id)

        if search:
            qs = qs.filter(
                Q(descripcion__icontains=search)
                | Q(numero_documento_proveedor__icontains=search)
                | Q(proveedor__razon_social__icontains=search)
            )

        # Incluir TODOS los documentos (anulados y no anulados) para mantener consecutividad
        return qs.order_by("-fecha", "-consecutivo")

    @staticmethod
    def get_detail(documento_uuid=None, sede_ids=None):
        """QuerySet optimizado para DETALLE de DocumentoSoporte.

        [OSF Fase F13] `sede_ids=None` (default) no restringe - mismo
        criterio NULL-safe de F7 (get_list). Antes de esta fase, retrieve/
        update/partial_update/destroy/anular en GastoViewSet solo filtraban
        por empresa (via get_qs_detail() generico), sin ningun chequeo de
        sede - mismo gap que F11 encontro y corrigio en Facturas.
        """
        qs = DocumentoSoporte.objects.all().select_related(
            "resolucion_dian", "proveedor", "usuario_anulacion"
        )
        if sede_ids is not None:
            qs = qs.filter(Q(sede_id__isnull=True) | Q(sede_id__in=sede_ids))
        if documento_uuid:
            return qs.filter(uuid=documento_uuid)
        return qs

    @staticmethod
    def get_siguiente_numero_preview(resolucion: ResolucionDIAN) -> dict:
        """
        Vista previa del siguiente numero de Doc. Soporte para pre-llenar el formulario.

        NO usa select_for_update. Es orientativo: el numero definitivo se asigna
        atomicamente en DocumentoCRUDService._obtener_siguiente_consecutivo().

        Returns dict:
          numero      int|None  Siguiente consecutivo disponible (None si agotado)
          formateado  str       Valor listo para inyectar en el campo (prefijo + numero)
          agotado     bool      True si el rango de la resolucion esta agotado
          disponibles int       Cantidad de consecutivos restantes en el rango
        """
        ultimo = DocumentoSoporte.objects.filter(resolucion_dian=resolucion).aggregate(
            max_val=Max("consecutivo")
        )["max_val"]

        siguiente = (ultimo + 1) if ultimo is not None else resolucion.rango_desde
        agotado = siguiente > resolucion.rango_hasta

        return {
            "numero": siguiente if not agotado else None,
            "formateado": resolucion.formar_consecutivo(siguiente) if not agotado else "",
            "agotado": agotado,
            "disponibles": max(0, resolucion.rango_hasta - siguiente + 1) if not agotado else 0,
        }

    @staticmethod
    def get_by_proyecto(proyecto_uuid, facturable: bool = None):
        """
        Lista los DocumentoSoporte activos y no anulados asociados a un
        proyecto (GASTOS_PROYECTOS_01, Pull Model via UUID opaco).

        No incluye anulados/inactivos: son los mismos gastos que participan
        en calcular_costo_gastos() de Proyectos (misma regla de inclusion).

        `facturable=None` (default) no filtra por el campo (comportamiento
        historico, usado por el widget "Gastos del Proyecto"). Pasar
        `facturable=False` es lo que usa el bloque de solo-lectura "Gastos No
        Facturables" (PLAN_PROYECTOS_FASE_3_EJECUCION_TIEMPOS_GASTOS_NO_
        FACTURABLES) para no duplicar query logic.
        """
        qs = DocumentoSoporte.objects.filter(
            proyecto_uuid=proyecto_uuid,
            activo=True,
            anulado=False,
        )
        if facturable is not None:
            qs = qs.filter(facturable=facturable)
        return (
            qs.select_related("proveedor", "resolucion_dian")
            .only(
                *DOCUMENTO_LIST_FIELDS,
                "resolucion_dian_id",
                "resolucion_dian__prefijo",
                "resolucion_dian__consecutivo",
                "proveedor__razon_social",
                "proveedor_id",
            )
            .order_by("-fecha", "-consecutivo")
        )

    @staticmethod
    def get_summary():
        """Calcula resumen de gastos para el mes actual."""
        hoy = fecha_referencia()
        mes_actual = hoy.strftime("%Y-%m")

        # Solo documentos NO anulados para el summary financiero
        qs_mes = DocumentoSoporte.objects.filter(
            fecha__year=hoy.year, fecha__month=hoy.month, anulado=False
        )

        from decimal import Decimal

        totales = qs_mes.aggregate(total_gastado=Sum("total"), count_documentos=Count("id"))

        return {
            "total_gastos_mes": str(totales["total_gastado"] or Decimal("0.00")),
            "documentos_emitidos": totales["count_documentos"] or 0,
            "periodo_actual": mes_actual,
        }
