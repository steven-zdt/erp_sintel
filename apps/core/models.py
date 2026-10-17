"""
Modelo base abstracto de ERP SINTEL (single-tenant).

Reemplaza SintelTenantBaseModel de crm_sintel: sin FK `empresa` (hay una
sola empresa, singleton en apps.empresa) y sin la guardia de save() que la
exigia. Solo aporta auditoria temporal.

Ejemplo:
    class MiModelo(BaseModel):
        nombre = models.CharField(max_length=255)

        class Meta(BaseModel.Meta):
            indexes = [models.Index(fields=["nombre"])]
"""

from django.db import models
from django.utils.translation import gettext_lazy as _


class BaseModel(models.Model):
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name=_("Creado"),
        db_index=True,
    )
    updated_at = models.DateTimeField(
        auto_now=True,
        verbose_name=_("Actualizado"),
        db_index=True,
    )

    class Meta:
        abstract = True
        ordering = ["-created_at"]

    def __str__(self):
        for attr in ("nombre", "razon_social", "titulo", "description"):
            if hasattr(self, attr):
                return f"{getattr(self, attr)}"
        return f"{self.__class__.__name__}({self.pk})"


class SedeAwareModel(BaseModel):
    """
    Mixin abstracto opt-in con el Contexto Organizacional Sede -> Area
    (ADR-003 de crm_sintel), sin la FK `empresa` que alli venia de
    SintelTenantBaseModel. Lo usan los documentos transaccionales de compras.

    - sede: obligatoria en formularios (blank=False), nullable en BD.
    - area: opcional.

    Si el modelo concreto declara su propio Meta.indexes, Django no fusiona
    indices de esta clase abstracta (por eso aqui no se declara ninguno: el
    db_index de cada FK ya cubre las consultas por sede/area).
    """

    sede = models.ForeignKey(
        "empresa.Sede",
        on_delete=models.PROTECT,
        related_name="%(app_label)s_%(class)s_related",
        verbose_name=_("Sede"),
        help_text=_("Sede propietaria del registro (Contexto Organizacional)."),
        null=True,
        blank=False,
        db_index=True,
    )
    area = models.ForeignKey(
        "empresa.Area",
        on_delete=models.SET_NULL,
        related_name="%(app_label)s_%(class)s_related",
        verbose_name=_("Area"),
        help_text=_("Area ejecutora/solicitante del registro (Contexto Organizacional). Opcional."),
        null=True,
        blank=True,
        db_index=True,
    )

    class Meta(BaseModel.Meta):
        abstract = True


__all__ = ["BaseModel", "SedeAwareModel"]
