from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin

from .forms import AdminLoginForm
from .models import AccesoFallido, User

admin.site.login_form = AdminLoginForm


@admin.register(User)
class UserAdmin(DjangoUserAdmin):
    list_display = ("email", "username", "first_name", "last_name", "rol", "is_active")
    list_filter = ("rol", "is_active", "is_staff")
    search_fields = ("email", "username", "first_name", "last_name")
    ordering = ("email",)
    fieldsets = DjangoUserAdmin.fieldsets + (("ERP", {"fields": ("rol", "telefono")}),)
    add_fieldsets = DjangoUserAdmin.add_fieldsets + (("ERP", {"fields": ("email", "rol")}),)


@admin.register(AccesoFallido)
class AccesoFallidoAdmin(admin.ModelAdmin):
    """Borrar el registro desbloquea el acceso."""

    list_display = ("identificador", "fallos", "esta_bloqueado", "bloqueado_hasta", "updated_at")
    search_fields = ("identificador",)
    actions = ("desbloquear",)

    @admin.display(description="Bloqueado", boolean=True)
    def esta_bloqueado(self, obj):
        from apps.usuarios import intentos

        return intentos.bloqueado(obj.identificador)

    @admin.action(description="Desbloquear los seleccionados", permissions=["delete"])
    def desbloquear(self, request, queryset):
        cuantos, _ = queryset.delete()
        self.message_user(request, f"Accesos desbloqueados: {cuantos}.")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
