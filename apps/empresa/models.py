"""
Modelos de la empresa (single-tenant).

- Empresa: singleton (UniqueConstraint sobre singleton_key=1).
- Sede / Area: catalogos organizacionales simples (decision D2 del plan:
  sin alcance organizacional por usuario).

MailInboxConfig (ingesta de correo) se migra en la Fase 6 del plan.
"""

import uuid as uuid_module

from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.core.models import BaseModel


class Empresa(BaseModel):
    """Datos fiscales y de configuracion de la empresa (instancia unica)."""

    singleton_key = models.PositiveSmallIntegerField(
        default=1,
        editable=False,
        verbose_name=_("Clave Singleton"),
        help_text=_("Campo tecnico para garantizar una sola empresa (siempre 1)"),
    )

    razon_social = models.CharField(
        max_length=255, verbose_name=_("Razon Social"), help_text=_("Nombre legal de la empresa")
    )
    nit = models.CharField(
        max_length=20,
        unique=True,
        verbose_name=_("NIT"),
        help_text=_("Numero de Identificacion Tributaria (sin DV)"),
    )
    dv = models.CharField(
        max_length=2,
        blank=True,
        null=True,
        verbose_name=_("Digito de Verificacion"),
        help_text=_("Digito verificador del NIT"),
    )
    direccion = models.CharField(
        max_length=500, default="", blank=True, verbose_name=_("Direccion")
    )
    ciudad = models.CharField(max_length=100, default="", blank=True, verbose_name=_("Ciudad"))
    departamento = models.CharField(
        max_length=100, default="", blank=True, verbose_name=_("Departamento")
    )
    email = models.EmailField(default="", blank=True, verbose_name=_("Email"))
    activa = models.BooleanField(default=True, verbose_name=_("Activa"))
    telefono = models.CharField(max_length=20, default="", blank=True, verbose_name=_("Telefono"))
    email_contacto = models.EmailField(default="", blank=True, verbose_name=_("Email de Contacto"))
    owner_email = models.EmailField(
        default="",
        blank=True,
        db_index=True,
        verbose_name=_("Email del Propietario"),
        help_text=_("Email del administrador principal. No exponer en la UI."),
    )
    regimen_tributario = models.CharField(
        max_length=50,
        default="NO_RESPONDE",
        blank=True,
        verbose_name=_("Regimen Tributario"),
    )
    moneda = models.CharField(
        max_length=8, default="COP", verbose_name=_("Moneda"), help_text=_("Codigo ISO 4217")
    )
    logo = models.ImageField(upload_to="logos/", blank=True, null=True, verbose_name=_("Logo"))
    website = models.URLField(blank=True, default="", verbose_name=_("Sitio Web"))

    class Meta:
        verbose_name = _("Empresa")
        verbose_name_plural = _("Empresas")
        ordering = ["razon_social"]
        constraints = [
            models.UniqueConstraint(
                fields=["singleton_key"],
                name="unique_singleton_empresa",
                violation_error_message=_("Solo se permite una empresa."),
            )
        ]

    def __str__(self):
        return f"{self.razon_social} ({self.nit})"

    def clean(self):
        """Normaliza campos de texto antes de guardar."""
        for campo in (
            "nit",
            "razon_social",
            "direccion",
            "ciudad",
            "departamento",
            "telefono",
            "website",
        ):
            valor = getattr(self, campo)
            if valor:
                setattr(self, campo, str(valor).strip())
        if self.dv:
            self.dv = str(self.dv).strip()[:2]
        for campo in ("email", "email_contacto", "owner_email"):
            valor = getattr(self, campo)
            if valor:
                setattr(self, campo, valor.lower().strip())

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    @classmethod
    def get_solo(cls):
        """Retorna la instancia unica o None si aun no se configuro."""
        return cls.objects.filter(singleton_key=1).first()


class Sede(BaseModel):
    """Sedes o sucursales de la empresa."""

    uuid = models.UUIDField(default=uuid_module.uuid4, unique=True, editable=False)
    nombre = models.CharField(max_length=150, unique=True, verbose_name=_("Nombre"))
    direccion = models.CharField(
        max_length=255, verbose_name=_("Direccion"), blank=True, default=""
    )
    telefono = models.CharField(max_length=50, verbose_name=_("Telefono"), blank=True, default="")
    encargado_nombre = models.CharField(
        max_length=150, verbose_name=_("Nombre del Encargado"), blank=True, default=""
    )

    class Meta:
        verbose_name = _("Sede")
        verbose_name_plural = _("Sedes")
        ordering = ["nombre"]

    def __str__(self):
        return f"{self.nombre}"


class Area(BaseModel):
    """Areas o departamentos operativos dentro de una Sede."""

    uuid = models.UUIDField(default=uuid_module.uuid4, unique=True, editable=False)
    sede = models.ForeignKey(
        Sede,
        on_delete=models.CASCADE,
        related_name="areas",
        verbose_name=_("Sede"),
        help_text=_("Sede a la que pertenece esta area"),
    )
    nombre = models.CharField(max_length=150, verbose_name=_("Nombre"))
    codigo_funcionamiento = models.CharField(
        max_length=50,
        verbose_name=_("Codigo de Funcionamiento"),
        help_text=_("Codigo unico identificador del area dentro de la sede"),
    )

    class Meta:
        verbose_name = _("Area")
        verbose_name_plural = _("Areas")
        ordering = ["nombre"]
        indexes = [
            models.Index(fields=["nombre"]),
            models.Index(fields=["codigo_funcionamiento"]),
        ]
        constraints = [
            models.UniqueConstraint(fields=["sede", "nombre"], name="unique_area_nombre_per_sede"),
            models.UniqueConstraint(
                fields=["sede", "codigo_funcionamiento"], name="unique_area_codigo_per_sede"
            ),
        ]

    def __str__(self):
        return f"{self.nombre} ({self.sede.nombre})"
