import uuid

from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils.translation import gettext_lazy as _

from .managers import UserManager


class Rol(models.TextChoices):
    """Roles del ERP (antes TenantProfile.rol en crm_sintel)."""

    ADMIN = "ADMIN", _("Administrador")
    OPERADOR = "OPERADOR", _("Operador")
    VISOR = "VISOR", _("Visor")


class User(AbstractUser):
    """
    Usuario del ERP (single-tenant).

    El rol vive aqui (no en un perfil por tenant): los permisos DRF de
    apps.core.api.permissions lo leen directamente desde request.user.rol.
    Los datos del colaborador (cargo, departamento) viven en perfil.Perfil.
    """

    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    email = models.EmailField(_("email address"), unique=True)
    telefono = models.CharField(_("Telefono"), max_length=20, blank=True)
    rol = models.CharField(_("Rol"), max_length=10, choices=Rol.choices, default=Rol.VISOR)

    objects = UserManager()

    REQUIRED_FIELDS = ["email"]

    class Meta:
        verbose_name = _("Usuario")
        verbose_name_plural = _("Usuarios")
        ordering = ["email"]

    def __str__(self):
        return self.email or self.username

    @property
    def es_admin(self) -> bool:
        return self.is_superuser or self.rol == Rol.ADMIN

    @property
    def puede_escribir(self) -> bool:
        return self.es_admin or self.rol == Rol.OPERADOR
