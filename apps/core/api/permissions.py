"""
Permisos DRF centrales basados en `request.user.rol` (usuarios.User).

Todas las apps importan permisos desde este modulo.

Jerarquia de roles:
  ADMIN    -> acceso total: CRUD + asignar roles + configuraciones
  OPERADOR -> lectura + escritura (segun app)
  VISOR    -> solo lectura

Un superusuario de Django se trata como ADMIN.
"""

from rest_framework import permissions
from rest_framework.permissions import SAFE_METHODS

ROL_ADMIN = "ADMIN"
ROL_OPERADOR = "OPERADOR"
ROL_VISOR = "VISOR"


def get_rol(user) -> str | None:
    """Rol efectivo del usuario autenticado (superuser cuenta como ADMIN)."""
    if not user or not user.is_authenticated:
        return None
    if user.is_superuser:
        return ROL_ADMIN
    return getattr(user, "rol", None)


class HasRole(permissions.BasePermission):
    """Verifica que el rol del usuario este en `view.required_roles`.

    Uso en ViewSet:
        required_roles = ["ADMIN", "OPERADOR"]
        permission_classes = [HasRole]

    Si la vista no declara `required_roles`, basta con estar autenticado.
    """

    def has_permission(self, request, view) -> bool:
        rol = get_rol(request.user)
        if rol is None:
            return False
        required_roles = getattr(view, "required_roles", None)
        if not required_roles:
            return True
        return rol in required_roles


class IsAdminRole(permissions.BasePermission):
    """Requiere rol ADMIN."""

    message = "Solo usuarios ADMIN pueden realizar esta operacion."

    def has_permission(self, request, view) -> bool:
        return get_rol(request.user) == ROL_ADMIN


class IsOperadorOrAdmin(permissions.BasePermission):
    """Requiere rol ADMIN u OPERADOR."""

    message = "Se requiere rol OPERADOR o ADMIN."

    def has_permission(self, request, view) -> bool:
        return get_rol(request.user) in (ROL_ADMIN, ROL_OPERADOR)


class IsOperadorOrAdminOrReadOnly(permissions.BasePermission):
    """Lectura para cualquier autenticado; escritura para OPERADOR y ADMIN."""

    message = "Se requiere rol OPERADOR o ADMIN para crear/editar/eliminar."

    def has_permission(self, request, view) -> bool:
        rol = get_rol(request.user)
        if rol is None:
            return False
        if request.method in SAFE_METHODS or getattr(view, "action", None) == "dt":
            return True
        return rol in (ROL_ADMIN, ROL_OPERADOR)


class IsAdminOrReadOnly(permissions.BasePermission):
    """Lectura para cualquier autenticado; escritura solo para ADMIN.

    La accion `dt` (listado server-side de DataTables) usa POST por
    convencion de la libreria pero es de LECTURA, por eso se permite.
    """

    message = "Solo usuarios ADMIN pueden crear/editar/eliminar."

    def has_permission(self, request, view) -> bool:
        rol = get_rol(request.user)
        if rol is None:
            return False
        if request.method in SAFE_METHODS or getattr(view, "action", None) == "dt":
            return True
        return rol == ROL_ADMIN


class IsAdminOrOperadorReadOnly(permissions.BasePermission):
    """Datos sensibles (nomina, salarios): VISOR no accede ni para leer.

    OPERADOR solo lee (y usa las acciones de calculo sin escritura: `dt`,
    `preview_calculo`); ADMIN escribe.
    """

    message = "Se requiere rol OPERADOR o ADMIN para consultar informacion de nomina."
    ACCIONES_DE_CALCULO = ("dt", "preview_calculo")

    def has_permission(self, request, view) -> bool:
        rol = get_rol(request.user)
        if rol == ROL_ADMIN:
            return True
        if rol != ROL_OPERADOR:
            return False
        return (
            request.method in SAFE_METHODS
            or getattr(view, "action", None) in self.ACCIONES_DE_CALCULO
        )


class RequiresHTTPSForWrites(permissions.BasePermission):
    """Fuera de DEBUG, toda escritura exige HTTPS (formularios con credenciales).

    `request.is_secure()` honra SECURE_PROXY_SSL_HEADER, asi que funciona detras
    de un proxy que termina TLS.
    """

    message = "Esta operacion requiere una conexion segura (HTTPS)."

    def has_permission(self, request, view) -> bool:
        from django.conf import settings

        if request.method in SAFE_METHODS or settings.DEBUG:
            return True
        return request.is_secure()
