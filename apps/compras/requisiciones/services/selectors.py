from decimal import Decimal

from django.db.models import Max, Prefetch, Q

from apps.compras.requisiciones.models import RequisicionCompra, RequisicionCotizacion
from apps.core.ejercicios import aplicar_ejercicio
from apps.core.services.organizational_filters import filter_by_scope
from apps.core.tipos_suministro import EQUIPOS, MANO_OBRA, MATERIALES

# Cotizacion de origen (OBLIGATORIA desde 2026-09-26) para el listado --
# Prefetch filtrado en vez de acceder a `.cotizaciones_vinculadas.all()` sin
# restriccion (evitaria N+1 en el listado). `to_attr` deja el resultado ya
# filtrado disponible sin otra query por fila.
_COTIZACION_ORIGEN_PREFETCH = Prefetch(
    "cotizaciones_vinculadas",
    queryset=RequisicionCotizacion.objects.filter(tipo_relacion="ORIGEN")
    .select_related("cotizacion")
    .only(
        "id",
        "requisicion_id",
        "cotizacion_id",
        "tipo_relacion",
        "cotizacion__uuid",
        "cotizacion__numero_cotizacion",
    ),
    to_attr="_cotizacion_origen_list",
)

REQUISICION_LIST_FIELDS = (
    "id",
    "uuid",
    "numero_documento",
    "consecutivo",
    "fecha_solicitud",
    "fecha_necesidad",
    "tipo",
    "prioridad",
    "estado",
    "moneda",
    "subtotal_estimado",
    "descuento_estimado",
    "impuestos_estimados",
    "retenciones_estimadas",
    "total_estimado",
    "sede_id",
    "area_id",
    "solicitante_id",
    "responsable_aprobacion_id",
    "proyecto_id",
)

REQUISICION_DETAIL_FIELDS = REQUISICION_LIST_FIELDS + (
    "justificacion",
    "observaciones",
    "plantilla_snapshot",
    "created_at",
    "updated_at",
)

# Perfil no tiene campos nombres/apellidos propios (__str__ usa
# user.email + cargo, apps/perfil/models.py:200-203) -- no se listan
# traversals aqui a proposito: con select_related('solicitante') sin ningun
# 'solicitante__x' en .only(), Django carga el objeto relacionado completo
# (sin restriccion) en vez de fallar por buscar columnas inexistentes.
_PROYECTO_TRAVERSALS = ("proyecto__nombre",)
_SEDE_TRAVERSALS = ("sede__nombre",)
_AREA_TRAVERSALS = ("area__nombre",)

# Estados considerados "activos" para efectos de flujo de compra -- una vez
# APROBADA, la solicitud de compra puede generar ordenes hasta quedar ATENDIDA.
ESTADOS_DISPONIBLES_PARA_COMPRA = (
    RequisicionCompra.Estado.APROBADA,
    RequisicionCompra.Estado.EN_PROCESO_COMPRA,
    RequisicionCompra.Estado.PARCIALMENTE_ATENDIDA,
)


# Grupos de una cotizacion tal como se muestran al armar la requisicion: (tipo, titulo, tipo en la
# requisicion, categoria del recurso). La mano de obra se cotiza como servicio.
GRUPOS_COTIZACION = (
    ("PRODUCTO", "Equipos", "BIEN", EQUIPOS),
    ("MATERIAL", "Materiales", "BIEN", MATERIALES),
    ("SERVICIO", "Mano de obra y servicios", "SERVICIO", MANO_OBRA),
)


def valores_cotizacion(cotizacion) -> dict:
    """Items de la cotizacion por grupo, con su costo (lo que se compra) y su valor cotizado."""
    items = list(cotizacion.items.all().order_by("orden", "id"))
    grupos = []
    for tipo, titulo, tipo_requisicion, categoria in GRUPOS_COTIZACION:
        filas = [
            {
                "item": i,
                "costo_total": (i.cantidad * i.costo_unitario).quantize(Decimal("0.01")),
            }
            for i in items
            if i.tipo_item == tipo
        ]
        if filas:
            grupos.append(
                {
                    "titulo": titulo,
                    "tipo_requisicion": tipo_requisicion,
                    "categoria": categoria,
                    "filas": filas,
                    "costo": sum(f["costo_total"] for f in filas),
                    "cotizado": sum((f["item"].subtotal_linea or 0) for f in filas),
                }
            )
    return {
        "cotizacion": cotizacion,
        "requisiciones": list(
            cotizacion.requisiciones_vinculadas.order_by("created_at").values_list(
                "requisicion__numero_documento", flat=True
            )
        ),
        "grupos": grupos,
        "costo": sum(g["costo"] for g in grupos),
        "cotizado": sum(g["cotizado"] for g in grupos),
    }


class RequisicionCompraSelector:
    """Selectores optimizados de solo lectura para RequisicionCompra."""

    @staticmethod
    def get_kpis() -> dict:
        """Cantidad y monto estimado por etapa del ciclo, para las tarjetas de la lista.

        Etapas: borrador -> por aprobar -> aprobada (espera su orden) -> en compra
        (en proceso o parcialmente atendida) -> atendida. Rechazadas y canceladas no
        tienen tarjeta: salen del ciclo.
        """
        from django.db.models import Count, Q, Sum

        qs = RequisicionCompraSelector.get_list()
        urgentes = Q(prioridad__in=("ALTA", "URGENTE"))

        def etapa(clave, *estados):
            filtro = Q(estado__in=estados)
            return {
                f"{clave}_n": Count("id", filter=filtro),
                f"{clave}_monto": Sum("total_estimado", filter=filtro),
            }

        agregados = qs.aggregate(
            **etapa("borrador", "BORRADOR"),
            **etapa("pendiente", "PENDIENTE_APROBACION"),
            **etapa("aprobada", "APROBADA"),
            **etapa("en_compra", "EN_PROCESO_COMPRA", "PARCIALMENTE_ATENDIDA"),
            **etapa("atendida", "ATENDIDA"),
            parcial_n=Count("id", filter=Q(estado="PARCIALMENTE_ATENDIDA")),
            pendientes_urgentes=Count("id", filter=Q(estado="PENDIENTE_APROBACION") & urgentes),
            aprobadas_urgentes=Count("id", filter=Q(estado="APROBADA") & urgentes),
        )
        resultado = {
            clave: {
                "n": agregados[f"{clave}_n"],
                "monto": agregados[f"{clave}_monto"] or 0,
            }
            for clave in ("borrador", "pendiente", "aprobada", "en_compra", "atendida")
        }
        resultado["parcial_n"] = agregados["parcial_n"]
        resultado["pendientes_urgentes"] = agregados["pendientes_urgentes"]
        resultado["aprobadas_urgentes"] = agregados["aprobadas_urgentes"]
        return resultado

    @staticmethod
    def get_list(search: str = None, estado: str = None, sede_ids=None, area_ids=None):
        qs = (
            aplicar_ejercicio(
                filter_by_scope(
                    RequisicionCompra.objects.all(), sede_ids=sede_ids, area_ids=area_ids
                ),
                "fecha_solicitud",
            )
            .select_related(
                "solicitante",
                "responsable_aprobacion",
                "proyecto",
                "sede",
                "area",
            )
            .prefetch_related(
                _COTIZACION_ORIGEN_PREFETCH,
            )
            .only(
                *REQUISICION_LIST_FIELDS,
                *_PROYECTO_TRAVERSALS,
                *_SEDE_TRAVERSALS,
                *_AREA_TRAVERSALS,
            )
        )

        if estado:
            qs = qs.filter(estado=estado)

        if search:
            qs = qs.filter(
                Q(numero_documento__icontains=search)
                | Q(justificacion__icontains=search)
                | Q(observaciones__icontains=search)
            )

        return qs.order_by("-fecha_solicitud", "-consecutivo")

    @staticmethod
    def get_detail(requisicion_uuid: str):
        return (
            RequisicionCompra.objects.filter(
                uuid=requisicion_uuid,
            )
            .select_related(
                "solicitante",
                "responsable_aprobacion",
                "proyecto",
                "sede",
                "area",
            )
            .prefetch_related(
                "items",
                "documentos",
                "cotizaciones_vinculadas__cotizacion",
                "facturas_vinculadas__factura",
                "ordenes_compra_vinculadas__orden_compra",
                "historial_estados",
            )
        )

    @staticmethod
    def get_pending_approval(sede_ids=None, area_ids=None):
        return RequisicionCompraSelector.get_list(
            estado=RequisicionCompra.Estado.PENDIENTE_APROBACION,
            sede_ids=sede_ids,
            area_ids=area_ids,
        )

    @staticmethod
    def get_available_for_purchase(sede_ids=None, area_ids=None):
        """Requisiciones que aun pueden generar (mas) OrdenCompra."""
        qs = (
            filter_by_scope(RequisicionCompra.objects.all(), sede_ids=sede_ids, area_ids=area_ids)
            .filter(estado__in=ESTADOS_DISPONIBLES_PARA_COMPRA)
            .select_related(
                "proyecto",
                "sede",
                "area",
            )
            .only(
                *REQUISICION_LIST_FIELDS,
                *_PROYECTO_TRAVERSALS,
                *_SEDE_TRAVERSALS,
                *_AREA_TRAVERSALS,
            )
        )
        return qs.order_by("-fecha_solicitud")

    @staticmethod
    def get_siguiente_consecutivo() -> int:
        max_consecutivo = RequisicionCompra.objects.filter().aggregate(max_val=Max("consecutivo"))[
            "max_val"
        ]
        return (max_consecutivo + 1) if max_consecutivo is not None else 1
