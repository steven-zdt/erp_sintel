"""
Acciones de UI por rol para la app perfil.

Las clases de permiso DRF viven en apps.core.api.permissions.
"""

from apps.core.api.permissions import get_rol

# Acciones disponibles por rol (SSoT para serializers y guards de UI).
ROLE_ACTIONS: dict[str, list[str]] = {
    "ADMIN": ["view", "edit", "delete", "create_profile", "assign_rol"],
    "OPERADOR": ["view", "edit"],
    "VISOR": ["view"],
}


def get_available_actions(user) -> list[str]:
    """Acciones permitidas al usuario solicitante segun su rol."""
    return ROLE_ACTIONS.get(get_rol(user) or "", [])


def get_permissions_context(user) -> dict:
    """Contexto de permisos del solicitante para el frontend."""
    rol = get_rol(user)
    if rol is None:
        return {}
    is_admin = rol == "ADMIN"

    from apps.perfil.services.business_service import PerfilBusinessService

    return {
        "can_edit_users": is_admin,
        "can_delete_users": is_admin,
        "can_assign_roles": is_admin,
        "can_create_profiles": is_admin,
        "is_owner": is_admin and PerfilBusinessService.is_primary_admin(user),
        "rol": rol,
        "user_id": user.pk,
    }
