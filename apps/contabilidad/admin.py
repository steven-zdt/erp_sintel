"""
Admin para la app contabilidad (por tenant).

WARNING: NORMATIVA: Actualizado para mostrar campos de normativa NIIF Colombia.
"""

from decimal import Decimal

from django.contrib import admin

from apps.core.formatting import formatear_cop

from .models import AsientoContable, CuentaContable, MovimientoContable, PagoConFondos


@admin.register(CuentaContable)
class CuentaContableAdmin(admin.ModelAdmin):
    """
    Admin para el modelo CuentaContable.

    WARNING: NORMATIVA: Incluye campo nivel para validación de normativa.
    """

    list_display = ["codigo", "nombre", "tipo", "nivel", "activa", "created_at"]
    list_filter = ["tipo", "nivel", "activa", "created_at"]
    search_fields = ["codigo", "nombre"]
    ordering = ["codigo"]
    fieldsets = (
        ("Información Básica", {"fields": ("codigo", "nombre", "tipo", "nivel", "descripcion")}),
        ("Relaciones", {"fields": ("cuenta_padre", "catalogo_referencia")}),
        ("Estado", {"fields": ("activa", "exige_tercero")}),
        ("Metadatos", {"fields": ("created_at",), "classes": ("collapse",)}),
    )
    readonly_fields = ["created_at"]


class SoloLecturaMixin:
    """El libro se consulta, no se modifica, desde el admin.

    La inmutabilidad de lo aprobado, la partida doble y los periodos cerrados se validan en el
    servicio de negocio: escribir desde aqui los saltaria (auditoria 2026-11-27, CTB-02).
    """

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class MovimientoContableInline(SoloLecturaMixin, admin.TabularInline):
    """
    Inline para movimientos de asiento.

    WARNING: NORMATIVA: Incluye campos de terceros y tributarios.
    """

    model = MovimientoContable
    extra = 2
    fields = [
        "orden",
        "cuenta",
        "debe",
        "haber",
        "descripcion",
        "tipo_tercero",
        "tercero_nit",
        "tercero_razon_social",
    ]
    readonly_fields = ["base_iva", "iva_generado", "iva_descontable", "retefuente", "reteica"]


@admin.register(AsientoContable)
class AsientoContableAdmin(SoloLecturaMixin, admin.ModelAdmin):
    """
    Admin para el modelo AsientoContable.

    WARNING: NORMATIVA: Incluye campos de comprobante y validación de partida doble.
    """

    list_display = [
        "numero",
        "fecha",
        "descripcion",
        "estado",
        "tipo_comprobante",
        "numero_comprobante",
        "total_debe",
        "total_haber",
        "diferencia_display",
        "created_at",
    ]
    list_filter = ["estado", "tipo_comprobante", "fecha", "created_at"]
    search_fields = ["numero", "descripcion", "numero_comprobante"]
    readonly_fields = [
        "total_debe",
        "total_haber",
        "created_at",
        "updated_at",
        "diferencia_display",
    ]
    inlines = [MovimientoContableInline]

    fieldsets = (
        ("Información Básica", {"fields": ("numero", "fecha", "descripcion", "estado")}),
        ("Comprobante (Trazabilidad)", {"fields": ("tipo_comprobante", "numero_comprobante")}),
        ("Totales", {"fields": ("total_debe", "total_haber", "diferencia_display")}),
        (
            "Periodo y origen",
            {
                "fields": (
                    "periodo_contable",
                    "tipo_comprobante_ref",
                    "documento_origen_app",
                    "documento_origen_modelo",
                    "documento_origen_id",
                    "documento_origen_numero",
                    "aprobado_por",
                    "fecha_aprobacion",
                    "creado_por",
                )
            },
        ),
        ("Metadatos", {"fields": ("created_at", "updated_at"), "classes": ("collapse",)}),
    )

    def diferencia_display(self, obj):
        """Muestra la diferencia entre debe y haber (debe ser 0 para estar cuadrado)."""
        diferencia = abs(obj.total_debe - obj.total_haber)
        if diferencia < Decimal("0.01"):
            return f"✓ {formatear_cop(diferencia)}"
        return f"ERROR: {formatear_cop(diferencia)}"

    diferencia_display.short_description = "Diferencia (Partida Doble)"


@admin.register(MovimientoContable)
class MovimientoContableAdmin(SoloLecturaMixin, admin.ModelAdmin):
    """
    Admin para el modelo MovimientoContable.

    WARNING: NORMATIVA: Incluye campos de terceros y tributarios según normativa colombiana.
    """

    list_display = [
        "asiento",
        "orden",
        "cuenta",
        "tercero_razon_social",
        "tercero_nit",
        "debe",
        "haber",
        "iva_generado",
        "iva_descontable",
        "retefuente",
        "reteica",
    ]
    list_filter = ["tipo_tercero", "asiento__estado", "cuenta"]
    search_fields = ["descripcion", "tercero_nit", "tercero_razon_social", "cuenta__codigo"]
    readonly_fields = ["base_iva", "iva_generado", "iva_descontable", "retefuente", "reteica"]
    ordering = ["asiento", "orden"]

    fieldsets = (
        ("Información Básica", {"fields": ("asiento", "cuenta", "descripcion", "orden")}),
        ("Valores", {"fields": ("debe", "haber")}),
        (
            "Tercero (Obligatorio según Normativa)",
            {"fields": ("tipo_tercero", "tercero_id", "tercero_nit", "tercero_razon_social")},
        ),
        (
            "Cálculos Tributarios (Automáticos)",
            {
                "fields": ("base_iva", "iva_generado", "iva_descontable", "retefuente", "reteica"),
                "classes": ("collapse",),
            },
        ),
    )


@admin.register(PagoConFondos)
class PagoConFondosAdmin(admin.ModelAdmin):
    list_display = (
        "documento_modelo",
        "documento_id",
        "monto",
        "tercero_razon_social",
        "created_at",
    )
    list_filter = ("documento_modelo",)
    search_fields = ("tercero_nit", "tercero_razon_social", "motivo")
