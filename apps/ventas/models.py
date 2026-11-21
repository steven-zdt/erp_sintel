import datetime
import uuid as uuid_module
from decimal import Decimal

from django.core.validators import MinValueValidator
from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.core.models import BaseModel
from apps.ventas.choices.ambito_plantilla import AMBITOS_PLANTILLA_VENTA


class ResolucionFacturacion(BaseModel):
    """
    Resolucion de Facturacion DIAN para la emision de Ventas.
    Controla el rango de consecutivos autorizado por la DIAN para cada tipo de documento.
    """

    class TipoDocumento(models.TextChoices):
        ELECTRONICA = "FE", _("Electronica")
        POS = "POS", _("Punto de Venta POS")
        PAPEL = "PAPEL", _("Papel")

    uuid = models.UUIDField(
        default=uuid_module.uuid4,
        editable=False,
        unique=True,
        db_index=True,
    )

    numero_resolucion = models.CharField(
        max_length=50,
        db_index=True,
        verbose_name=_("Numero de Resolucion DIAN"),
    )

    prefijo = models.CharField(
        max_length=10,
        blank=True,
        verbose_name=_("Prefijo"),
        help_text=_("Ej: SETP, FE, PV. Dejar vacio si no aplica."),
    )

    tipo = models.CharField(
        max_length=10,
        choices=TipoDocumento.choices,
        default=TipoDocumento.ELECTRONICA,
        db_index=True,
        verbose_name=_("Tipo de Documento"),
    )

    fecha_resolucion = models.DateField(
        verbose_name=_("Fecha de Emision DIAN"),
        help_text=_("Fecha en la que la DIAN emitio la resolucion"),
    )

    fecha_desde = models.DateField(
        verbose_name=_("Vigencia Desde"),
        help_text=_("Fecha de inicio de vigencia"),
        default=datetime.date.today,
    )

    fecha_hasta = models.DateField(
        verbose_name=_("Vigencia Hasta"),
        help_text=_("Fecha de vencimiento de la resolucion"),
    )

    rango_desde = models.IntegerField(
        validators=[MinValueValidator(1)],
        verbose_name=_("Rango Desde"),
    )

    rango_hasta = models.IntegerField(
        validators=[MinValueValidator(1)],
        verbose_name=_("Rango Hasta"),
    )

    consecutivo_actual = models.IntegerField(
        default=1,
        db_index=True,
        verbose_name=_("Consecutivo Actual"),
        help_text=_("Proximo numero a asignar. Se incrementa automaticamente."),
    )

    vigente = models.BooleanField(
        default=True,
        db_index=True,
        verbose_name=_("Vigente (Activa)"),
        help_text=_("Solo una resolucion por tipo puede estar marcada como vigente."),
    )

    def formar_numero(self):
        """Retorna el numero de factura completo: prefijo + consecutivo_actual."""
        if self.prefijo:
            return f"{self.prefijo}{self.consecutivo_actual}"
        return str(self.consecutivo_actual)

    def esta_en_rango(self):
        """Verifica que el consecutivo_actual no haya superado el rango_hasta."""
        return self.consecutivo_actual <= self.rango_hasta

    def esta_vigente_en_fecha(self, fecha_ref=None):
        """Verifica vigencia de fechas."""
        if fecha_ref is None:
            fecha_ref = datetime.date.today()
        return self.fecha_desde <= fecha_ref <= self.fecha_hasta

    def clean(self):
        from django.core.exceptions import ValidationError

        if self.rango_desde and self.rango_hasta and self.rango_desde > self.rango_hasta:
            raise ValidationError(
                {"rango_hasta": _("El rango_hasta debe ser mayor o igual a rango_desde.")}
            )
        if self.fecha_desde and self.fecha_hasta and self.fecha_desde > self.fecha_hasta:
            raise ValidationError(
                {
                    "fecha_hasta": _(
                        "La vigencia termina antes de empezar (fecha_hasta < fecha_desde)."
                    )
                }
            )

    class Meta(BaseModel.Meta):
        verbose_name = _("Resolucion de Facturacion")
        verbose_name_plural = _("Resoluciones de Facturacion")
        ordering = ["-vigente", "-fecha_resolucion"]
        indexes = [
            models.Index(fields=["vigente"]),
            models.Index(fields=["tipo"]),
        ]

    def __str__(self):
        return f"{self.prefijo or 'SIN-PREFIJO'} {self.rango_desde}-{self.rango_hasta} ({self.numero_resolucion})"


class PlantillaVenta(BaseModel):
    """
    Plantilla de gobernanza de una venta segun el tipo de persona del cliente (natural / juridica):
    que debe traer la venta, sus limites de valor, plazo, items e IVA y lo que se exige para
    vincularle su factura. Sus `parametros` (JSON, ver services/plantilla_parametros.py) se editan
    desde la UI sin tocar codigo.

    Una plantilla activa por ambito (GENERAL o un tipo de persona). Duplicar crea una version
    nueva; cada venta guarda una copia (`Venta.plantilla_snapshot`), asi editarla no altera las
    ventas ya hechas.
    """

    uuid = models.UUIDField(default=uuid_module.uuid4, unique=True, editable=False, db_index=True)
    nombre = models.CharField(max_length=120)
    version = models.PositiveIntegerField(default=1)
    descripcion = models.TextField(blank=True, default="")
    ambito = models.CharField(max_length=30, choices=AMBITOS_PLANTILLA_VENTA, default="GENERAL")
    parametros = models.JSONField(default=dict)
    activa = models.BooleanField(default=False, db_index=True)
    vigente_desde = models.DateField(null=True, blank=True)

    class Meta(BaseModel.Meta):
        verbose_name = _("Plantilla de venta")
        verbose_name_plural = _("Plantillas de venta")
        ordering = ["-activa", "nombre", "-version"]
        constraints = [
            models.UniqueConstraint(
                fields=["nombre", "version"], name="uniq_plantilla_venta_nombre_version"
            ),
            models.UniqueConstraint(
                fields=["ambito"],
                condition=models.Q(activa=True),
                name="uniq_plantilla_venta_activa_por_ambito",
            ),
        ]

    def __str__(self):
        return f"{self.nombre} v{self.version}"


class Venta(BaseModel):
    """
    Master Record comercial de la empresa antes y despues de la emision DIAN.

    Estados:
    - BORRADOR: venta registrada, factura aun no emitida.
    - FACTURADA_DIAN: factura electronica generada y vinculada.
    - ANULADA: venta cancelada (la factura asociada permanece para auditoria).
    """

    class Estado(models.TextChoices):
        BORRADOR = "BORRADOR", _("Borrador")
        FACTURADA_DIAN = "FACTURADA_DIAN", _("Facturada DIAN")
        ANULADA = "ANULADA", _("Anulada")

    uuid = models.UUIDField(
        default=uuid_module.uuid4,
        editable=False,
        unique=True,
        db_index=True,
    )

    cliente = models.ForeignKey(
        "clientes.Cliente",
        on_delete=models.PROTECT,
        related_name="ventas",
        verbose_name=_("Cliente"),
    )

    proyecto = models.ForeignKey(
        "proyectos.Proyecto",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ventas",
        verbose_name=_("Proyecto"),
    )

    resolucion = models.ForeignKey(
        ResolucionFacturacion,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="ventas_asociadas",
        verbose_name=_("Resolucion de Facturacion"),
    )

    factura_asociada = models.OneToOneField(
        "facturas.Factura",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="venta_origen",
        verbose_name=_("Factura electronica DIAN"),
    )

    # Gobernanza: plantilla del tipo de persona del cliente con la que nacio la venta y copia
    # congelada de sus reglas (editar la plantilla no cambia las ventas ya hechas). Nullable solo
    # por el historico: toda venta nueva la lleva.
    plantilla = models.ForeignKey(
        "ventas.PlantillaVenta",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ventas",
        verbose_name=_("Plantilla de gobernanza"),
    )
    plantilla_snapshot = models.JSONField(null=True, blank=True, editable=False)

    cotizacion_uuid = models.UUIDField(
        null=True,
        blank=True,
        unique=True,
        db_index=True,
        verbose_name=_("Cotizacion de origen"),
        help_text=_(
            "Soft-reference (sin FK) a la Cotizacion desde la que se convirtio "
            "esta Venta -- COTIZACIONES-01. unique=True garantiza idempotencia: "
            "una Cotizacion solo puede generar una Venta."
        ),
    )

    fecha_emision = models.DateField(verbose_name=_("Fecha de emision"))
    fecha_vencimiento = models.DateField(
        null=True, blank=True, verbose_name=_("Fecha de vencimiento")
    )

    estado = models.CharField(
        max_length=16,
        choices=Estado.choices,
        default=Estado.BORRADOR,
        db_index=True,
    )

    numero_factura = models.CharField(
        max_length=50,
        null=True,
        blank=True,
        db_index=True,
        verbose_name=_("Numero de Factura"),
        help_text=_("Numero asignado por la resolucion. Ej: FE1001"),
    )

    observaciones = models.TextField(blank=True)

    subtotal = models.DecimalField(max_digits=16, decimal_places=2, default=Decimal("0.00"))
    impuestos = models.DecimalField(max_digits=16, decimal_places=2, default=Decimal("0.00"))
    total_neto = models.DecimalField(max_digits=16, decimal_places=2, default=Decimal("0.00"))

    # IVA AIU (2026-11-18): el IVA va solo sobre la utilidad. Nace de la cotizacion AIU (con sus %, y los
    # totales salen de apps/core/aiu.py) o de la factura AIU; al vincular la factura manda la factura.
    aplica_aiu = models.BooleanField(default=False, db_index=True)
    porcentaje_aiu_admin = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    porcentaje_aiu_imprevistos = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    porcentaje_aiu_utilidad = models.DecimalField(max_digits=5, decimal_places=2, default=0)

    class Meta(BaseModel.Meta):
        verbose_name = _("Venta")
        verbose_name_plural = _("Ventas")
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["estado"]),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(subtotal__gte=Decimal("0.00")),
                name="ventas_venta_subtotal_gte_cero",
            ),
            models.CheckConstraint(
                condition=models.Q(total_neto__gte=Decimal("0.00")),
                name="ventas_venta_total_neto_gte_cero",
            ),
        ]

    def __str__(self):
        return f"Venta {self.uuid} - {self.estado}"


class ItemVenta(BaseModel):
    """
    Linea de una Venta. Referencia a Producto o Servicio del catalogo de inventario.
    """

    venta = models.ForeignKey(
        Venta,
        on_delete=models.CASCADE,
        related_name="items",
        verbose_name=_("Venta"),
    )

    producto = models.ForeignKey(
        "inventario.Producto",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="items_venta",
        verbose_name=_("Producto"),
    )

    servicio = models.ForeignKey(
        "inventario.Servicio",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="items_venta",
        verbose_name=_("Servicio"),
    )

    descripcion = models.CharField(max_length=500)
    cantidad = models.DecimalField(max_digits=12, decimal_places=4, default=Decimal("1.0000"))
    precio_unitario = models.DecimalField(max_digits=16, decimal_places=2)
    porcentaje_iva = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("0.00"))
    subtotal = models.DecimalField(max_digits=16, decimal_places=2, default=Decimal("0.00"))

    class Meta(BaseModel.Meta):
        ordering = ["id"]

    def save(self, *args, **kwargs):
        cant = self.cantidad or Decimal("0")
        pu = self.precio_unitario or Decimal("0")
        self.subtotal = cant * pu
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.descripcion} x {self.cantidad}"


class CargaNotaCredito(BaseModel):
    """Cada archivo de nota credito de VENTA cargado desde Ventas > Notas credito (2026-11-21).

    Es el registro de lo que se subio y en que quedo, para que ninguna nota se pierda:
    - VINCULADA: se creo la `facturas.NotaCredito` contra su factura de venta (o ya existia con ese CUDE).
    - PENDIENTE_FACTURA: el XML es valido pero la factura que anula no esta en el ERP. No se asume nada: queda
      aqui con sus datos y se vincula sola al sincronizar cuando la factura se cargue.
    - CONFLICTO: la factura ya tiene otra nota credito (el modelo admite una por factura) u otro rechazo de negocio.
    - NO_ES_NOTA / AJENA / ERROR: no es una nota credito, no la emitio la empresa, o no se pudo leer.
    - SIN_REFERENCIA: nota sin factura referenciada (tipo DIAN 22). Un ADMIN la asocia con motivo.
    - SIN_XML: la reporta la DIAN (reporte de documentos) pero el ERP no tiene su XML: solo se lista.
    """

    class Estado(models.TextChoices):
        VINCULADA = "VINCULADA", _("Vinculada a su factura")
        PENDIENTE_FACTURA = "PENDIENTE_FACTURA", _("Pendiente: la factura no está en el ERP")
        CONFLICTO = "CONFLICTO", _("Conflicto")
        NO_ES_NOTA = "NO_ES_NOTA", _("No es una nota crédito")
        AJENA = "AJENA", _("No la emitió la empresa")
        ERROR = "ERROR", _("No se pudo leer")
        SIN_REFERENCIA = "SIN_REFERENCIA", _("Sin factura referenciada")
        SIN_XML = "SIN_XML", _("Reportada por la DIAN, sin XML")

    class Naturaleza(models.TextChoices):
        VENTA = "VENTA", _("Emitida (venta)")
        COMPRA = "COMPRA", _("Recibida (compra)")

    class Origen(models.TextChoices):
        XML = "XML", _("Archivo XML")
        DIAN_LISTADO = "DIAN_LISTADO", _("Reporte de la DIAN")

    uuid = models.UUIDField(default=uuid_module.uuid4, unique=True, editable=False, db_index=True)
    naturaleza = models.CharField(max_length=10, choices=Naturaleza.choices, default=Naturaleza.VENTA)
    origen = models.CharField(max_length=15, choices=Origen.choices, default=Origen.XML)
    nombre_archivo = models.CharField(max_length=255)
    sha256 = models.CharField(max_length=64, unique=True)
    xml_content = models.TextField(blank=True, default="")
    estado = models.CharField(max_length=20, choices=Estado.choices, db_index=True)
    mensaje = models.CharField(max_length=500, blank=True, default="")

    numero = models.CharField(max_length=200, blank=True, default="")
    cude = models.CharField(max_length=200, blank=True, default="", db_index=True)
    fecha_emision = models.DateTimeField(null=True, blank=True)
    cliente_nit = models.CharField(max_length=40, blank=True, default="")
    cliente_nombre = models.CharField(max_length=255, blank=True, default="")
    subtotal = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal("0"))
    impuestos = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal("0"))
    total = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal("0"))
    motivo = models.TextField(blank=True, default="")
    ref_factura_numero = models.CharField(max_length=200, blank=True, default="")
    ref_factura_cufe = models.CharField(max_length=200, blank=True, default="")
    # Asociacion manual (nota sin BillingReference, tipo DIAN 22): la decide un ADMIN con su motivo; nunca el sistema.
    ref_manual = models.BooleanField(default=False)
    asociacion_motivo = models.TextField(blank=True, default="")
    asociado_por = models.ForeignKey(
        "perfil.Perfil", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    nota_credito = models.ForeignKey(
        "facturas.NotaCredito",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="cargas_ventas",
    )
    subido_por = models.ForeignKey(
        "perfil.Perfil", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    procesado_en = models.DateTimeField(null=True, blank=True)

    class Meta(BaseModel.Meta):
        verbose_name = _("Carga de nota crédito de venta")
        verbose_name_plural = _("Cargas de notas crédito de venta")
        ordering = ("-created_at",)

    def __str__(self):
        return f"{self.numero or self.nombre_archivo}: {self.estado}"
