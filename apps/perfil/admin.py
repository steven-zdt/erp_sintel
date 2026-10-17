from django.contrib import admin

from apps.perfil.models import Departamento, Perfil


@admin.register(Perfil)
class PerfilAdmin(admin.ModelAdmin):
    list_display = ["user", "cargo", "departamento", "telefono_corporativo", "created_at"]
    list_filter = ["departamento", "created_at"]
    search_fields = ["user__email", "user__username", "cargo", "departamento__nombre"]
    readonly_fields = ["created_at", "updated_at"]
    list_select_related = ["user", "departamento"]

    fieldsets = (
        ("Usuario", {"fields": ("user",)}),
        ("Informacion Laboral", {"fields": ("cargo", "departamento", "telefono_corporativo")}),
        ("Perfil", {"fields": ("avatar",)}),
        ("Configuracion", {"fields": ("configuracion",)}),
        ("Fechas", {"fields": ("created_at", "updated_at"), "classes": ("collapse",)}),
    )


@admin.register(Departamento)
class DepartamentoAdmin(admin.ModelAdmin):
    list_display = ["nombre", "activo", "created_at"]
    search_fields = ["nombre"]
