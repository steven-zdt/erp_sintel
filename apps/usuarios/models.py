import uuid

from django.contrib.auth.models import AbstractUser
from django.db import models
from django.db.models.functions import Lower
from django.utils.translation import gettext_lazy as _

from apps.core.models import BaseModel

from .managers import UserManager


class Rol(models.TextChoices):
    """Roles del ERP (antes TenantProfile.rol en crm_sintel)."""

    ADMIN = "ADMIN", _("Administrador")
    OPERADOR = "OPERADOR", _("Operador")
    VISOR = "VISOR", _("Visor")


class AccesoFallido(BaseModel):
    """
    Fallos de inicio de sesion por identificador (email o usuario), exista o no la cuenta.

    Vive en la BD y no en la cache para que el bloqueo siga funcionando sin Redis y sea el mismo en todos los
    procesos. Borrar la fila desbloquea (`manage.py desbloquear_acceso` o /admin/).
    """

    identificador = models.CharField(_("Identificador"), max_length=254, unique=True)
    fallos = models.PositiveIntegerField(_("Fallos"), default=0)
    primer_fallo = models.DateTimeField(_("Primer fallo"))
    bloqueado_hasta = models.DateTimeField(_("Bloqueado hasta"), null=True, blank=True)

    class Meta:
        verbose_name = _("Acceso fallido")
        verbose_name_plural = _("Accesos fallidos")
        ordering = ["-updated_at"]

    def __str__(self):
        return self.identificador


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
        constraints = [
            models.UniqueConstraint(Lower("email"), name="usuarios_user_email_ci_uniq"),
        ]

    def save(self, *args, **kwargs):
        # El email es el identificador de login: se guarda en minusculas para que "A@x.com" y
        # "a@x.com" sean la misma cuenta.
        if self.email:
            self.email = self.email.strip().lower()
            update_fields = kwargs.get("update_fields")
            if update_fields is not None and "email" not in update_fields:
                kwargs["update_fields"] = [*update_fields, "email"]
        super().save(*args, **kwargs)

    def __str__(self):
        return self.email or self.username

    @property
    def es_admin(self) -> bool:
        return self.is_superuser or self.rol == Rol.ADMIN

    @property
    def puede_escribir(self) -> bool:
        return self.es_admin or self.rol == Rol.OPERADOR
