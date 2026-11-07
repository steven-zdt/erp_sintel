"""
Tabla server-rendered (django-tables2) para categorias de Inventario. Los
listados de Productos, Servicios y Activos Fijos migraron a DataTables (ver
docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md) -- ProductoTable
retirada, ver ProductoViewSet.dt(); ServicioTable retirada, ver
ServicioViewSet.dt(); ActivoFijoTable retirada, ver ActivoFijoViewSet.dt()
(sus KPIs se extrajeron a ActivoFijoKpisView, ver views.py).

"Movimientos Recientes" (Kardex) NO se migra -- consume
`get_movimientos_timeline()`, que combina MovimientoInventario +
HistorialServicio en una lista de dicts en Python (Ledger Universal), el
mismo tipo de vista agregada cross-model que ya quedo fuera de alcance en
`contabilidad` (ver REPORTE_FASE_5_BIS_CONTABILIDAD.md §2).
"""

import django_tables2 as tables
from django.utils.html import format_html
from django.utils.safestring import mark_safe

from apps.inventario.models import CategoriaItem

_BADGE_APLICACION = {
    "TODO": ("bi-grid", "Todo"),
    "PRODUCTO": ("bi-box-seam", "Productos"),
    "SERVICIO": ("bi-tools", "Servicios"),
    "ACTIVO": ("bi-pc-display", "Activos fijos"),
}


class CategoriaItemTable(tables.Table):
    nombre = tables.Column(verbose_name="Nombre")
    descripcion = tables.Column(
        verbose_name="Descripción",
        default=mark_safe('<span class="text-muted small">Sin descripción</span>'),
    )
    aplicacion = tables.Column(verbose_name="Se usa en")
    activo = tables.Column(verbose_name="Estado")
    acciones = tables.Column(empty_values=(), orderable=False, verbose_name="")

    class Meta:
        model = CategoriaItem
        fields = ()
        sequence = ("nombre", "descripcion", "aplicacion", "activo", "acciones")
        attrs = {"class": "table table-hover align-middle mb-0", "id": "tabla-categorias"}
        row_attrs = {"data-uuid": lambda record: str(record.uuid)}
        empty_text = "Aún no tienes categorías: crea la primera con «Nueva categoría»"
        order_by = "nombre"

    def render_nombre(self, value):
        return format_html(
            '<div class="erp-party"><span class="erp-avatar" style="--avatar-bg:#64748b;border-radius:10px" '
            'aria-hidden="true"><i class="bi bi-tag"></i></span>'
            '<div class="erp-party__name">{}</div></div>',
            value,
        )

    def render_descripcion(self, value):
        if not value:
            return mark_safe('<span class="text-muted small">Sin descripción</span>')
        return format_html('<span class="small">{}</span>', value)

    def render_aplicacion(self, value):
        icono, label = _BADGE_APLICACION.get(value, ("bi-tag", value or "-"))
        return format_html('<span class="erp-badge"><i class="bi {}"></i>{}</span>', icono, label)

    def render_activo(self, value):
        if value:
            return mark_safe(
                '<span class="erp-badge erp-badge--ok"><i class="bi bi-check-circle-fill"></i>Activa</span>'
            )
        return mark_safe(
            '<span class="erp-badge"><i class="bi bi-pause-circle"></i>Inactiva</span>'
        )

    def render_acciones(self, record):
        return format_html(
            '<div class="btn-group btn-group-sm" role="group">'
            '<button type="button" class="btn btn-outline-secondary btn-edit-categoria solo-admin" data-uuid="{0}" title="Editar" aria-label="Editar categoría">'
            '<i class="bi bi-pencil"></i></button>'
            '<button type="button" class="btn btn-outline-danger btn-delete-categoria solo-admin" data-uuid="{0}" title="Eliminar" aria-label="Eliminar categoría">'
            '<i class="bi bi-trash"></i></button>'
            "</div>",
            record.uuid,
        )
