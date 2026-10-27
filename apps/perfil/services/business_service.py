"""
Reglas de negocio de Perfil y Departamento.

Diferencias con crm_sintel:
- Sin TenantMembership: todo usuario activo pertenece a la unica empresa.
- El administrador principal es el que coincide con Empresa.owner_email.
- El rol se asigna sobre User.rol.
"""

import logging

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q

from apps.empresa.models import Empresa
from apps.perfil.models import Departamento, Perfil
from apps.usuarios.models import Rol

from .crud_service import DepartamentoCRUDService, PerfilCRUDService

logger = logging.getLogger(__name__)


class PerfilBusinessService:
    def __init__(self):
        self.crud = PerfilCRUDService()

    @staticmethod
    def is_primary_admin(user) -> bool:
        """True si el usuario es el administrador principal (Empresa.owner_email)."""
        if not user.email:
            return False
        return Empresa.objects.filter(owner_email__iexact=user.email).exists()

    @staticmethod
    def _tiene_poder_admin(user) -> bool:
        return user.is_superuser or user.rol == Rol.ADMIN

    @classmethod
    def _proteger_admin(cls, user, actor, accion: str) -> None:
        """Quien administra no puede quedarse (ni dejar al ERP) sin un ADMIN: un ADMIN no se quita el acceso
        a si mismo, nadie se lo quita al administrador principal y siempre queda otro ADMIN activo."""
        if not cls._tiene_poder_admin(user):
            return
        if actor is not None and actor.pk == user.pk:
            raise ValidationError(f"No puedes {accion} tu propio usuario administrador.")
        if cls.is_primary_admin(user):
            raise ValidationError(f"No se puede {accion} al administrador principal.")
        User = get_user_model()
        quedan = (
            User.objects.filter(is_active=True)
            .filter(Q(rol=Rol.ADMIN) | Q(is_superuser=True))
            .exclude(pk=user.pk)
            .exists()
        )
        if not quedan:
            raise ValidationError(f"No se puede {accion} al unico administrador activo.")

    def get_or_initialize_profile(self, user) -> Perfil:
        """Obtiene o crea el perfil del usuario.

        Auto-Admin: si el usuario es el administrador principal y no tiene rol
        ADMIN, se eleva automaticamente.
        """
        profile = Perfil.objects.select_related("user", "departamento").filter(user=user).first()
        if not profile:
            profile = self.crud.create_profile(user)
        if user.rol != Rol.ADMIN and self.is_primary_admin(user):
            user.rol = Rol.ADMIN
            user.save(update_fields=["rol"])
        return profile

    def list_profiles(self):
        from .selectors import PerfilSelector

        return PerfilSelector.get_list()

    def create_profile_for_user(self, data: dict) -> Perfil:
        """Crea un perfil (y el usuario si no existe).

        Un usuario nuevo se crea con contrasena inutilizable: se activa via
        recuperacion de contrasena.
        """
        User = get_user_model()

        email = (data.get("email") or "").strip().lower()
        username = (data.get("username") or "").strip()
        if not email and not username:
            raise ValidationError("Se requiere email o username para identificar al usuario.")

        user = None
        if email:
            user = User.objects.filter(email=email).first()
        if not user and username:
            user = User.objects.filter(username=username).first()

        if not user:
            if not email:
                raise ValidationError("Se requiere email para crear un usuario nuevo.")
            first_name = (data.get("first_name") or "").strip()
            if not first_name:
                raise ValidationError(
                    "Se requiere nombre (first_name) para crear un usuario nuevo."
                )
            try:
                user = User.objects.create_user(
                    username=username or None,
                    email=email,
                    password=None,
                    first_name=first_name,
                    last_name=(data.get("last_name") or "").strip(),
                )
            except IntegrityError:
                raise ValidationError(
                    "No se pudo crear el usuario: email o username ya existente."
                ) from None
            logger.info("[perfil:create] Usuario creado: %s (sin contrasena)", email)

        if Perfil.objects.filter(user=user).exists():
            raise ValidationError("Ya existe un perfil para este usuario.")
        if not user.is_active:
            user.is_active = True
            user.save(update_fields=["is_active"])

        defaults = {}
        if data.get("cargo"):
            defaults["cargo"] = str(data["cargo"]).strip()
        if data.get("telefono_corporativo"):
            defaults["telefono_corporativo"] = str(data["telefono_corporativo"]).strip()

        departamento_uuid = str(
            data.get("departamento_uuid") or data.get("departamento") or ""
        ).strip()
        if departamento_uuid:
            dept = Departamento.objects.filter(uuid=departamento_uuid).only("id").first()
            if not dept:
                raise ValidationError("El departamento indicado no existe.")
            defaults["departamento"] = dept

        with transaction.atomic():
            profile = self.crud.create_profile(user, defaults=defaults)
            if data.get("rol") in Rol.values:
                self.crud.assign_rol(profile, data["rol"])
        return profile

    def get_profile(self, profile_uuid) -> Perfil:
        from .selectors import PerfilSelector

        try:
            profile = PerfilSelector.get_detail(profile_uuid)
        except ValueError, ValidationError:
            profile = None
        if not profile:
            raise Perfil.DoesNotExist("Perfil no encontrado.")
        return profile

    def update_user_profile(self, user, data: dict) -> Perfil:
        """Actualiza el perfil propio; rechaza intentos de reasignar el usuario."""
        incoming_user = data.get("user_id") or data.get("user")
        if incoming_user is not None and str(incoming_user) != str(user.id):
            raise ValidationError("El payload no puede reasignar el usuario del perfil.")
        profile = self.get_or_initialize_profile(user)
        return self.crud.update_profile(profile, data)

    def update_profile_by_uuid(self, profile_uuid, data: dict) -> Perfil:
        return self.crud.update_profile(self.get_profile(profile_uuid), data)

    def delete_profile(self, profile_uuid, actor=None):
        """Elimina el perfil Y desactiva al usuario: sin esto seguiria entrando con su rol y el perfil se
        recrearia solo al primer uso."""
        profile = self.get_profile(profile_uuid)
        self._proteger_admin(profile.user, actor, "eliminar")
        with transaction.atomic():
            user = profile.user
            if user.is_active:
                user.is_active = False
                user.save(update_fields=["is_active"])
            return self.crud.delete_profile(profile)

    def assign_rol(self, profile_uuid, new_rol: str, actor=None) -> Perfil:
        if new_rol not in Rol.values:
            raise ValidationError(f"Rol invalido: '{new_rol}'. Opciones validas: {Rol.values}")
        profile = self.get_profile(profile_uuid)
        if new_rol != Rol.ADMIN:
            self._proteger_admin(profile.user, actor, "quitar el rol de administrador a")
        return self.crud.assign_rol(profile, new_rol)

    def set_active(self, profile_uuid, activo: bool, actor=None) -> Perfil:
        """Activa o desactiva el acceso del usuario sin borrar su perfil ni su historial."""
        profile = self.get_profile(profile_uuid)
        if not activo:
            self._proteger_admin(profile.user, actor, "desactivar")
        user = profile.user
        if user.is_active != activo:
            user.is_active = activo
            user.save(update_fields=["is_active"])
        return profile

    @staticmethod
    def create_departamento(data: dict) -> Departamento:
        nombre = (data.get("nombre") or "").strip()
        if Departamento.objects.filter(nombre__iexact=nombre).exists():
            raise ValidationError({"nombre": "Ya existe un departamento con este nombre."})
        return DepartamentoCRUDService.create_departamento(
            nombre, data.get("descripcion") or "", data.get("activo", True)
        )

    @staticmethod
    def update_departamento(departamento: Departamento, data: dict) -> Departamento:
        nombre = (data.get("nombre") or "").strip()
        if (
            nombre
            and Departamento.objects.filter(nombre__iexact=nombre)
            .exclude(pk=departamento.pk)
            .exists()
        ):
            raise ValidationError({"nombre": "Ya existe un departamento con este nombre."})
        return DepartamentoCRUDService.update_departamento(departamento, data)

    @staticmethod
    def delete_departamento(departamento: Departamento) -> None:
        DepartamentoCRUDService.delete_departamento(departamento)
