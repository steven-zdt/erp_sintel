from django.contrib import admin

from .models import Area, DatoContadorF2593, Empresa, MailInboxConfig, Sede


@admin.register(Empresa)
class EmpresaAdmin(admin.ModelAdmin):
    list_display = ["razon_social", "nit", "dv", "regimen_tributario", "moneda", "created_at"]
    search_fields = ["razon_social", "nit", "email_contacto"]
    readonly_fields = ["created_at", "updated_at"]

    fieldsets = (
        ("Informacion Basica", {"fields": ("razon_social", "activa")}),
        ("Datos Fiscales", {"fields": ("nit", "dv", "regimen_tributario")}),
        (
            "Direccion y Contacto",
            {
                "fields": (
                    "direccion",
                    "ciudad",
                    "departamento",
                    "telefono",
                    "email",
                    "email_contacto",
                    "owner_email",
                )
            },
        ),
        ("Configuracion", {"fields": ("moneda", "logo", "website")}),
        ("Metadatos", {"fields": ("created_at", "updated_at"), "classes": ("collapse",)}),
    )

    def has_add_permission(self, request):
        return not Empresa.objects.exists()


@admin.register(Sede)
class SedeAdmin(admin.ModelAdmin):
    list_display = ["nombre", "direccion", "telefono", "encargado_nombre"]
    search_fields = ["nombre", "direccion", "encargado_nombre"]


@admin.register(Area)
class AreaAdmin(admin.ModelAdmin):
    list_display = ["nombre", "codigo_funcionamiento", "sede"]
    list_filter = ["sede"]
    search_fields = ["nombre", "codigo_funcionamiento"]
    list_select_related = ["sede"]


@admin.register(MailInboxConfig)
class MailInboxConfigAdmin(admin.ModelAdmin):
    """Sin campos de contrasena: el admin no cifra; se cambian desde la UI/API (servicio)."""

    list_display = ["nombre", "provider", "email_address", "imap_host", "is_active", "updated_at"]
    list_filter = ["provider", "is_active"]
    search_fields = ["nombre", "email_address", "imap_host"]
    exclude = ["imap_password", "smtp_password"]
    readonly_fields = ["uuid", "created_at", "updated_at"]


@admin.register(DatoContadorF2593)
class DatoContadorF2593Admin(admin.ModelAdmin):
    list_display = ("anio", "periodo", "aportes_pension", "tarifas_ica", "fuente", "updated_at")
    list_filter = ("anio",)
    ordering = ("-anio", "-periodo")
