"""
Perfil del colaborador (antes perfil.TenantProfile en crm_sintel).

- El rol vive en usuarios.User (decision D1); Perfil solo guarda datos del
  colaborador.
- Sin empresa, alcance ni sedes/areas asignadas (decision D2).
- Las FKs de negocio que en crm_sintel apuntaban a perfil.TenantProfile
  apuntan aqui a perfil.Perfil.
"""

import uuid

from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.core.models import BaseModel


class Departamento(BaseModel):
    """Departamento organizacional para agrupar perfiles."""

    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    nombre = models.CharField(max_length=100, unique=True, verbose_name=_("Nombre"))
    descripcion = models.TextField(blank=True, null=True, verbose_name=_("Descripcion"))
    activo = models.BooleanField(default=True, verbose_name=_("Activo"))

    class Meta:
        verbose_name = "Departamento"
        verbose_name_plural = "Departamentos"
        ordering = ["nombre"]

    def __str__(self):
        return f"{self.nombre}"


class Perfil(BaseModel):
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="perfil",
        verbose_name=_("Usuario"),
    )
    cargo = models.CharField(max_length=100, blank=True, null=True, verbose_name=_("Cargo"))
    departamento = models.ForeignKey(
        Departamento,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="perfiles",
        verbose_name=_("Departamento"),
    )
    telefono_corporativo = models.CharField(
        max_length=20, blank=True, null=True, verbose_name=_("Telefono Corporativo")
    )
    avatar = models.ImageField(
        upload_to="perfiles/avatars/", blank=True, null=True, verbose_name=_("Avatar")
    )
    configuracion = models.JSONField(
        default=dict,
        null=True,
        blank=True,
        verbose_name=_("Configuracion"),
        help_text=_("Preferencias de UI del colaborador (JSON)."),
    )

    class Meta:
        verbose_name = "Perfil del Colaborador"
        verbose_name_plural = "Perfiles de Colaboradores"

    def __str__(self):
        return f"{getattr(self.user, 'email', 'Sin email')} - {self.cargo or 'Sin cargo'}"

    @property
    def rol(self) -> str:
        """Rol efectivo (vive en User; superuser cuenta como ADMIN)."""
        return "ADMIN" if self.user.is_superuser else self.user.rol

    def get_rol_display(self) -> str:
        return self.user.get_rol_display()
