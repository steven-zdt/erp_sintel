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

import uuid as uuid_module

from django.conf import settings
from django.core.files.storage import FileSystemStorage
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


__all__ = ["BaseModel", "SedeAwareModel", "Ejercicio"]


# --- Soporte documental del RUT ------------------------------------------------------------------
# El PDF del RUT se guarda al momento de la lectura (antes de procesarlo) para control y soporte, en el
# storage privado: nunca en MEDIA_ROOT (nginx lo sirve sin autenticacion). Solo se descarga por el endpoint
# autenticado /api/v1/documentos/rut/archivos/<uuid>/.
rut_storage = FileSystemStorage(location=str(settings.PRIVATE_MEDIA_ROOT))


def _rut_storage() -> FileSystemStorage:
    """Callable para el FileField: la migracion guarda esta referencia, no la ruta absoluta."""
    return rut_storage


def _ruta_rut(instance: ArchivoRut, filename: str) -> str:
    return f"rut/{instance.uuid}.pdf"


class ArchivoRut(BaseModel):
    """PDF de un RUT leido por el RUT Digest, con su huella y la entidad a la que quedo vinculado."""

    class Entidad(models.TextChoices):
        EMPRESA = "EMPRESA", _("Empresa")
        CLIENTE = "CLIENTE", _("Cliente")
        PROVEEDOR = "PROVEEDOR", _("Proveedor")

    uuid = models.UUIDField(default=uuid_module.uuid4, unique=True, editable=False)
    archivo = models.FileField(storage=_rut_storage, upload_to=_ruta_rut, max_length=200)
    nombre_original = models.CharField(max_length=255, blank=True, default="")
    sha256 = models.CharField(max_length=64, db_index=True)
    tamano = models.PositiveIntegerField(default=0)
    subido_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    entidad_tipo = models.CharField(max_length=10, choices=Entidad.choices, blank=True, default="")
    entidad_ref = models.CharField(
        max_length=64,
        blank=True,
        default="",
        help_text=_("uuid del cliente/proveedor; pk de la empresa"),
    )
    vinculado_en = models.DateTimeField(null=True, blank=True)

    class Meta(BaseModel.Meta):
        db_table = "core_archivo_rut"
        indexes = [models.Index(fields=["entidad_tipo", "entidad_ref"])]

    def __str__(self):
        return f"RUT {self.nombre_original or self.uuid} ({self.sha256[:8]})"


# --- Ejercicios anuales ---------------------------------------------------------------------------
class Ejercicio(BaseModel):
    """Periodo de trabajo anual (2024, 2025, 2026...).

    El ejercicio de cada registro se DERIVA de su fecha de negocio: no hay columna `ejercicio` en las
    tablas transaccionales (ver PROPUESTA_ARQUITECTURA_EJERCICIOS.md). Un ejercicio SOLO_CONSULTA
    no tiene periodos contables, asi que el Pull no puede contabilizarlo.
    """

    class Estado(models.TextChoices):
        ABIERTO = "ABIERTO", _("Abierto")
        HISTORICO = "HISTORICO", _("Historico")
        CERRADO = "CERRADO", _("Cerrado")

    class Tratamiento(models.TextChoices):
        CONTABILIZA = "CONTABILIZA", _("Contabiliza")
        SOLO_CONSULTA = "SOLO_CONSULTA", _("Solo consulta contable")

    uuid = models.UUIDField(default=uuid_module.uuid4, unique=True, editable=False)
    anio = models.PositiveSmallIntegerField(unique=True, verbose_name=_("Año"))
    fecha_inicio = models.DateField()
    fecha_fin = models.DateField()
    estado = models.CharField(max_length=10, choices=Estado.choices, default=Estado.ABIERTO)
    tratamiento_contable = models.CharField(
        max_length=14, choices=Tratamiento.choices, default=Tratamiento.CONTABILIZA
    )
    observaciones = models.TextField(blank=True, default="")
    creado_por = models.ForeignKey(
        "perfil.Perfil", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta(BaseModel.Meta):
        db_table = "core_ejercicio"
        ordering = ["-anio"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(fecha_fin__gte=models.F("fecha_inicio")),
                name="core_ejercicio_rango_valido",
            ),
        ]

    def __str__(self):
        return str(self.anio)

    @property
    def permite_cargar(self) -> bool:
        return self.estado in (self.Estado.ABIERTO, self.Estado.HISTORICO)

    @property
    def permite_operar(self) -> bool:
        return self.estado == self.Estado.ABIERTO

    @property
    def permite_contabilizar(self) -> bool:
        return (
            self.estado == self.Estado.ABIERTO
            and self.tratamiento_contable == self.Tratamiento.CONTABILIZA
        )

    @property
    def es_solo_consulta(self) -> bool:
        """El ejercicio no genera asientos (SOLO_CONSULTA): sus reportes no son un cierre contable."""
        return self.tratamiento_contable == self.Tratamiento.SOLO_CONSULTA
