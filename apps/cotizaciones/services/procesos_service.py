"""
Procesos que abre una cotizacion aprobada (factura, requisiciones de compra, proyecto y venta).

Es solo seguimiento: ninguno es requisito para aprobar ni para abrir otro.
"""

from django.db.models import Count, OuterRef, Q, Subquery, Value
from django.db.models.functions import Coalesce, Concat, NullIf

PREFIJO_PROYECTO = "PRJ-COT-"


def codigo_proyecto(cotizacion) -> str:
    """Codigo del proyecto que `convertir_a_proyecto` crea para esta cotizacion."""
    return f"{PREFIJO_PROYECTO}{cotizacion.codigo_unico or cotizacion.numero_cotizacion}"


def proyecto_de(cotizacion):
    """Proyecto vinculado desde Proyectos o creado desde la cotizacion (None si no hay)."""
    from apps.proyectos.models import Proyecto

    return (
        Proyecto.objects.filter(cotizacion=cotizacion).first()
        or Proyecto.objects.filter(codigo=codigo_proyecto(cotizacion)).first()
    )


def requisiciones_de(cotizacion) -> list[dict]:
    from apps.compras.requisiciones.models import RequisicionCotizacion

    vinculos = (
        RequisicionCotizacion.objects.filter(cotizacion=cotizacion)
        .select_related("requisicion")
        .prefetch_related("requisicion__ordenes_compra_vinculadas__orden_compra")
        .order_by("created_at")
    )
    return [
        {
            "requisicion": v.requisicion,
            "ordenes": [o.orden_compra for o in v.requisicion.ordenes_compra_vinculadas.all()],
        }
        for v in vinculos
    ]


def anotar_procesos(qs):
    """`factura_numero`, `requisicion_numero` (la primera), `requisiciones_total` y `proyecto_codigo`
    para el listado de cotizaciones."""
    from apps.compras.requisiciones.models import RequisicionCotizacion
    from apps.facturas.models import Factura
    from apps.proyectos.models import Proyecto

    return qs.annotate(
        codigo_de_proyecto=Concat(
            Value(PREFIJO_PROYECTO),
            Coalesce(NullIf("codigo_unico", Value("")), "numero_cotizacion"),
        )
    ).annotate(
        factura_numero=Subquery(
            Factura.objects.filter(cotizacion_uuid=OuterRef("uuid")).values("numero")[:1]
        ),
        requisicion_numero=Subquery(
            RequisicionCotizacion.objects.filter(cotizacion=OuterRef("pk"))
            .order_by("created_at")
            .values("requisicion__numero_documento")[:1]
        ),
        requisiciones_total=Subquery(
            RequisicionCotizacion.objects.filter(cotizacion=OuterRef("pk"))
            .order_by()
            .values("cotizacion")
            .annotate(total=Count("pk"))
            .values("total")[:1]
        ),
        proyecto_codigo=Subquery(
            Proyecto.objects.filter(
                Q(cotizacion=OuterRef("pk")) | Q(codigo=OuterRef("codigo_de_proyecto"))
            ).values("codigo")[:1]
        ),
    )
