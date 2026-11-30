"""
Modelos de contabilidad (single-tenant: una sola empresa, sin FK empresa).
"""

import uuid
from decimal import Decimal

from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.core.validators import MinValueValidator
from django.db import models, transaction
from django.utils.translation import gettext_lazy as _

from apps.contabilidad.guarda import AsientoQuerySet, LineaQuerySet, PeriodoQuerySet
from apps.core.models import BaseModel

# ============================================================================
# CHOICES - Normativa Colombiana (NIIF PYMES)
# ============================================================================

TIPO_COMPROBANTE_CHOICES = [
    ("FVE", _("Factura de Venta Electrónica")),
    ("CE", _("Comprobante de Egreso")),
    ("RC", _("Recibo de Caja")),
    ("GN", _("Nota General")),
    ("ND", _("Nota Débito")),
    ("NC", _("Nota Crédito")),
]

TIPO_TERCERO_CHOICES = [
    ("CLIENTE", _("Cliente")),
    ("PROVEEDOR", _("Proveedor")),
    ("EMPLEADO", _("Empleado")),
    ("OTRO", _("Otro Tercero")),
]


class CatalogoMaestroNIIF(BaseModel):
    """
    Catalogo Maestro NIIF Colombia (SSoT).
    Solo requiere 'codigo'; nombre/nivel/naturaleza son editable=False (auto-seteados desde catalogo).
    Poblar con: python manage.py poblar_catalogo_niif
    """

    NATURALEZA_CHOICES = [
        ("D", _("Débito/Deudora")),
        ("C", _("Crédito/Acreedora")),
    ]

    codigo = models.CharField(
        max_length=20,
        unique=True,
        verbose_name=_("Código NIIF"),
        help_text=_("Código oficial de la cuenta según NIIF Colombia"),
    )
    nombre = models.CharField(
        max_length=200,
        editable=False,
        verbose_name=_("Nombre Oficial"),
        help_text=_(
            "Nombre oficial de la cuenta según NIIF Colombia (auto-seteado desde catálogo)"
        ),
    )
    nivel = models.IntegerField(
        editable=False,
        verbose_name=_("Nivel"),
        help_text=_(
            "Nivel de la cuenta: 1 (Clase), 2 (Grupo), 4 (Cuenta), 6 (Subcuenta) (auto-seteado desde catálogo)"
        ),
    )
    naturaleza = models.CharField(
        max_length=1,
        choices=NATURALEZA_CHOICES,
        editable=False,
        verbose_name=_("Naturaleza"),
        help_text=_(
            "Naturaleza de la cuenta: D (Débito/Deudora), C (Crédito/Acreedora) (auto-seteado desde catálogo)"
        ),
    )
    activa = models.BooleanField(
        default=True,
        verbose_name=_("Activa"),
        help_text=_("Indica si la cuenta está activa en el catálogo"),
    )

    class Meta(BaseModel.Meta):
        verbose_name = _("Catálogo Maestro NIIF")
        verbose_name_plural = _("Catálogo Maestro NIIF")
        ordering = ["codigo"]
        indexes = [
            models.Index(fields=["codigo"]),
            models.Index(fields=["nivel"]),
        ]

    def __str__(self):
        return f"{self.codigo} - {self.nombre}"

    def get_tipo_cuenta(self):
        """
        Determina el tipo de cuenta basado en el primer dígito del código.

        Returns:
            str: ACTIVO, PASIVO, PATRIMONIO, INGRESO, GASTO, COSTO
        """
        if not self.codigo:
            return None

        primer_digito = self.codigo[0]
        tipos = {
            "1": "ACTIVO",
            "2": "PASIVO",
            "3": "PATRIMONIO",
            "4": "INGRESO",
            "5": "GASTO",
            "6": "COSTO",
        }
        return tipos.get(primer_digito)


class CuentaContable(BaseModel):
    """
    Plan de cuentas contables.
    """

    TIPO_CUENTA_CHOICES = [
        ("ACTIVO", _("Activo")),
        ("PASIVO", _("Pasivo")),
        ("PATRIMONIO", _("Patrimonio")),
        ("INGRESO", _("Ingreso")),
        ("GASTO", _("Gasto")),
    ]

    # WARNING: v2.37: UUID para lookup público (no expone PK interno)
    uuid = models.UUIDField(
        default=uuid.uuid4,
        editable=False,
        unique=True,
        db_index=True,
        verbose_name=_("UUID"),
        help_text=_("Identificador único público para la API"),
    )

    codigo = models.CharField(
        max_length=20,
        unique=True,
        verbose_name=_("Código"),
        help_text=_("Código único de la cuenta contable"),
    )
    nombre = models.CharField(
        max_length=200, verbose_name=_("Nombre"), help_text=_("Nombre de la cuenta contable")
    )
    tipo = models.CharField(
        max_length=20, choices=TIPO_CUENTA_CHOICES, verbose_name=_("Tipo de Cuenta")
    )
    descripcion = models.TextField(blank=True, null=True, verbose_name=_("Descripción"))
    nivel = models.PositiveSmallIntegerField(
        default=1, verbose_name=_("Nivel"), help_text=_("Nivel jerárquico de la cuenta (1-6)")
    )
    cuenta_padre = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="cuentas_hijas",
        verbose_name=_("Cuenta Padre"),
        help_text=_("Cuenta contable padre (para jerarquía)"),
    )
    catalogo_referencia = models.ForeignKey(
        "CatalogoMaestroNIIF",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="cuentas_vinculadas",
        verbose_name=_("Referencia Catálogo NIIF"),
        help_text=_("Vínculo con el catálogo maestro oficial NIIF"),
    )
    activa = models.BooleanField(
        default=True,
        verbose_name=_("Activa"),
        help_text=_("Indica si la cuenta está habilitada para registros"),
    )

    exige_tercero = models.BooleanField(
        default=False,
        db_default=False,
        verbose_name=_("Exige Tercero"),
        help_text=_(
            "Un asiento no se aprueba si una linea de esta cuenta no indica el NIT del tercero"
        ),
    )

    class Meta(BaseModel.Meta):
        verbose_name = _("Cuenta Contable")
        verbose_name_plural = _("Cuentas Contables")
        ordering = ["codigo"]
        indexes = [
            models.Index(fields=["nivel"]),  # WARNING: NORMATIVA: Índice para validación de nivel
        ]

    def __str__(self):
        return f"{self.codigo} - {self.nombre}"


class TipoComprobante(BaseModel):
    """
    Define los tipos de documentos contables (plantillas).
    Permite prefijos y consecutivos dinámicos por tipo (ej: CC, RC, ND).
    """

    # Identificador público v3.5
    uuid = models.UUIDField(default=uuid.uuid4, editable=False, unique=True, db_index=True)

    codigo = models.CharField(max_length=10, verbose_name=_("Código/Sigla"))
    nombre = models.CharField(max_length=100, verbose_name=_("Nombre del Comprobante"))
    prefijo = models.CharField(max_length=5, blank=True, null=True, verbose_name=_("Prefijo"))
    consecutivo_actual = models.PositiveIntegerField(
        default=1, verbose_name=_("Consecutivo Actual")
    )

    activa = models.BooleanField(default=True, verbose_name=_("Activa"))

    class Meta(BaseModel.Meta):
        verbose_name = _("Tipo de Comprobante")
        verbose_name_plural = _("Tipos de Comprobante")
        ordering = ["codigo"]
        unique_together = [["codigo"]]

    def __str__(self):
        return f"{self.codigo} - {self.nombre}"

    def obtener_siguiente_numero(self):
        """
        Retorna el siguiente número formateado con prefijo.

        REM P0-04 (docs/remediation/REM-P0-04.md): antes de esta correccion,
        este metodo era el UNICO generador de numeracion de todo el sistema
        sin select_for_update() -- leia self.consecutivo_actual (que pudo
        haberse cargado antes en memoria, potencialmente obsoleto), lo
        incrementaba y guardaba, sin bloqueo de fila. Bajo concurrencia real
        (2 usuarios contabilizando al mismo tiempo) esto podia generar
        IntegrityError no controlado (choque contra el unique=True de
        AsientoContable.numero) o saltar un consecutivo. Se re-obtiene la fila
        bajo select_for_update() dentro del propio metodo -- mismo patron ya
        usado en cotizaciones/compras/ventas/empleados -- para que sea seguro
        sin importar como el llamador haya obtenido `self`.
        """
        with transaction.atomic():
            locked = TipoComprobante.objects.select_for_update().get(pk=self.pk)
            numero = str(locked.consecutivo_actual).zfill(5)
            locked.consecutivo_actual += 1
            locked.save(update_fields=["consecutivo_actual"])
        self.consecutivo_actual = locked.consecutivo_actual
        return f"{locked.prefijo}{numero}" if locked.prefijo else numero


class AsientoContable(BaseModel):
    """
    Asiento contable.

    v3.0: Integración centralizada — trazabilidad a documento origen + soporte reversales
    """

    objects = AsientoQuerySet.as_manager()

    ESTADO_CHOICES = [
        ("BORRADOR", _("Borrador")),
        ("APROBADO", _("Aprobado")),
        ("CERRADO", _("Cerrado")),
    ]

    # WARNING: v2.37: UUID para lookup público (no expone PK interno)
    uuid = models.UUIDField(
        default=uuid.uuid4,
        editable=False,
        unique=True,
        db_index=True,
        verbose_name=_("UUID"),
        help_text=_("Identificador único público para la API"),
    )

    numero = models.CharField(
        max_length=50,
        unique=True,
        verbose_name=_("Número de Asiento"),
        help_text=_("Número único del asiento (auto-generado)"),
    )
    fecha = models.DateField(verbose_name=_("Fecha del Asiento"))
    descripcion = models.TextField(
        verbose_name=_("Descripción"), help_text=_("Descripción del asiento contable")
    )
    estado = models.CharField(
        max_length=20, choices=ESTADO_CHOICES, default="BORRADOR", verbose_name=_("Estado")
    )

    # WARNING: NORMATIVA: Tipo de comprobante para trazabilidad
    tipo_comprobante = models.CharField(
        max_length=5,
        choices=TIPO_COMPROBANTE_CHOICES,
        blank=True,
        null=True,
        verbose_name=_("Tipo de Comprobante (Legado)"),
        help_text=_("Tipo de documento que originó el asiento (FVE, CE, RC, GN, ND, NC)"),
    )
    tipo_comprobante_ref = models.ForeignKey(
        "TipoComprobante",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="asientos",
        verbose_name=_("Tipo de Comprobante"),
        help_text=_("Vínculo dinámico a la plantilla de comprobante"),
    )
    numero_comprobante = models.CharField(
        max_length=50,
        blank=True,
        null=True,
        verbose_name=_("Número de Comprobante"),
        help_text=_("Consecutivo que el sistema asigna al aprobar el asiento"),
    )

    # v3.0: Trazabilidad a documento origen (idempotencia)
    documento_origen_app = models.CharField(
        max_length=30,
        blank=True,
        null=True,
        verbose_name=_("App de Origen"),
        help_text=_("App que generó el asiento: facturas, gastos, empleados, inventario"),
    )
    documento_origen_modelo = models.CharField(
        max_length=50,
        blank=True,
        null=True,
        verbose_name=_("Modelo de Origen"),
        help_text=_("Modelo que generó el asiento: Factura, DocumentoSoporte, Devengo"),
    )
    documento_origen_id = models.PositiveIntegerField(
        blank=True,
        null=True,
        verbose_name=_("ID del Documento Origen"),
        help_text=_("PK en la app de origen"),
    )
    documento_origen_numero = models.CharField(
        max_length=50,
        blank=True,
        null=True,
        verbose_name=_("Número del Documento Origen"),
        help_text=_("Número visible del documento origen (factura, recibo, etc.)"),
    )
    documento_origen_reversado = models.BooleanField(
        default=False,
        verbose_name=_("Es Reversal"),
        help_text=_("Indica si este asiento es reversal de otro"),
    )
    asiento_reversado = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="reversales",
        verbose_name=_("Asiento Reversado"),
        help_text=_("Asiento original que fue reversado por este"),
    )
    # Rastro de la aprobacion (auditoria contabilidad #2, 2026-10-24): quien aprobo y cuando.
    aprobado_por = models.ForeignKey(
        "perfil.Perfil",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="asientos_aprobados",
        verbose_name=_("Aprobado Por"),
        help_text=_("Perfil que aprobo el asiento (vacio en los aprobados antes del rastro)"),
    )
    fecha_aprobacion = models.DateTimeField(
        blank=True, null=True, verbose_name=_("Fecha de Aprobacion")
    )
    # Autoria (auditoria contabilidad CTB-06, 2026-11-27).
    creado_por = models.ForeignKey(
        "perfil.Perfil",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="asientos_creados",
        verbose_name=_("Creado Por"),
        help_text=_("Vacio en los generados por la integracion automatica y en el historico"),
    )
    periodo_contable = models.ForeignKey(
        "PeriodoContable",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="asientos",
        verbose_name=_("Periodo Contable"),
        help_text=_("Período contable al que pertenece el asiento"),
    )

    # Totales (deben cuadrar: debe = haber) - WARNING: NORMATIVA: Partida Doble Estricta
    debe_total = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
        verbose_name=_("Total Débito"),
    )
    haber_total = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
        verbose_name=_("Total Crédito"),
    )

    # Legado: mantener compatibilidad
    total_debe = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
        verbose_name=_("Total Débito (legado)"),
        editable=False,
    )
    total_haber = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
        verbose_name=_("Total Crédito (legado)"),
        editable=False,
    )

    class Meta(BaseModel.Meta):
        verbose_name = _("Asiento Contable")
        verbose_name_plural = _("Asientos Contables")
        ordering = ["-fecha", "-numero"]
        indexes = [
            models.Index(fields=["fecha"]),
            models.Index(fields=["estado"]),
            models.Index(
                fields=["tipo_comprobante", "numero_comprobante"]
            ),  # WARNING: NORMATIVA: Trazabilidad
            models.Index(
                fields=["documento_origen_app", "documento_origen_modelo", "documento_origen_id"]
            ),  # v3.0: Idempotencia
        ]
        # WARNING: [PERF-C1] Respaldo de idempotencia a nivel de base de datos.
        # Contabilizador._validar_no_existe() ya verifica con un .exists() antes de
        # guardar, pero sin esta constraint dos transacciones concurrentes pueden pasar
        # ambas el .exists() antes de que cualquiera haga commit (race condition) y
        # generar dos asientos para el mismo documento origen. Se excluyen los reversales
        # (documento_origen_reversado=True) porque estos reutilizan intencionalmente el
        # mismo documento_origen_* que el asiento original (ver Contabilizador.reversar_asiento).
        constraints = [
            models.UniqueConstraint(
                fields=[
                    "documento_origen_app",
                    "documento_origen_modelo",
                    "documento_origen_id",
                ],
                condition=models.Q(
                    documento_origen_reversado=False, documento_origen_id__isnull=False
                ),
                name="uniq_asiento_documento_origen_no_reversado",
            ),
        ]

    def __str__(self):
        return f"{self.numero} - {self.fecha}"

    def save(self, *args, **kwargs):
        """Sync debe_total/haber_total with new fields for compatibility. Todo asiento que queda APROBADO
        registra cuando (el quien lo pone el servicio que conoce al usuario)."""
        self.total_debe = self.debe_total
        self.total_haber = self.haber_total
        if self.estado == "APROBADO" and self.fecha_aprobacion is None:
            from django.utils import timezone

            self.fecha_aprobacion = timezone.now()
            if kwargs.get("update_fields") is not None:
                kwargs["update_fields"] = {*kwargs["update_fields"], "fecha_aprobacion"}
        super().save(*args, **kwargs)


class MovimientoContable(BaseModel):
    """
    Movimiento contable (partida de un asiento).

    Cada asiento tiene múltiples movimientos (partidas).

    v3.0: Integración centralizada — soporte para centro_costo_id + cuenta_codigo directo
    """

    objects = LineaQuerySet.as_manager()

    asiento = models.ForeignKey(
        AsientoContable,
        on_delete=models.CASCADE,
        related_name="movimientos",
        verbose_name=_("Asiento"),
    )
    # v3.0: Direct cuenta_codigo lookup (para resolver cuentas sin FK)
    cuenta_codigo = models.CharField(
        max_length=20,
        blank=True,
        null=True,
        verbose_name=_("Código de Cuenta"),
        help_text=_("Código PUC de la cuenta (ej: 130505). Si se completa, se usa en lugar de FK."),
    )
    # Legado: FK a CuentaContable
    cuenta = models.ForeignKey(
        CuentaContable,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        verbose_name=_("Cuenta Contable"),
        help_text=_(
            "Cuenta contable (debe ser de nivel 6 según normativa). Legado si cuenta_codigo está presente."
        ),
    )
    tipo_tercero = models.CharField(
        max_length=20,
        choices=TIPO_TERCERO_CHOICES,
        blank=True,
        null=True,
        verbose_name=_("Tipo de Tercero"),
        help_text=_("Tipo de tercero asociado al movimiento (obligatorio para medios magnéticos)"),
    )
    tercero_id = models.PositiveIntegerField(
        blank=True,
        null=True,
        verbose_name=_("ID del Tercero"),
        help_text=_("ID del tercero (Cliente, Proveedor, Empleado u otro)"),
    )
    tercero_nit = models.CharField(
        max_length=32,
        blank=True,
        null=True,
        verbose_name=_("NIT/CC del Tercero"),
        help_text=_("Número de identificación del tercero (NIT, CC, CE, etc.)"),
    )
    tercero_razon_social = models.CharField(
        max_length=200,
        blank=True,
        null=True,
        verbose_name=_("Razón Social del Tercero"),
        help_text=_("Nombre o razón social del tercero"),
    )
    debe = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
        verbose_name=_("Débito"),
    )
    haber = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
        verbose_name=_("Crédito"),
    )
    descripcion = models.TextField(
        blank=True,
        null=True,
        verbose_name=_("Descripción"),
        help_text=_("Descripción del movimiento"),
    )
    # v3.0: Centro de costo para análisis por proyecto (sin FK — referencia desacoplada)
    centro_costo_id = models.PositiveIntegerField(
        blank=True,
        null=True,
        verbose_name=_("ID del Centro de Costo"),
        help_text=_("ID del proyecto/centro de costo (sin FK — referencia desacoplada)"),
    )
    base_iva = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal("0.00"),
        verbose_name=_("Base IVA"),
        help_text=_("Base gravable para cálculo de IVA"),
    )
    iva_generado = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal("0.00"),
        verbose_name=_("IVA Generado"),
        help_text=_("IVA generado (cuenta 240805)"),
    )
    iva_descontable = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal("0.00"),
        verbose_name=_("IVA Descontable"),
        help_text=_("IVA descontable (cuenta 240810)"),
    )
    retefuente = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal("0.00"),
        verbose_name=_("Retención en la Fuente"),
        help_text=_("Retención en la fuente (cuenta 2365)"),
    )
    reteica = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal("0.00"),
        verbose_name=_("Retención ICA"),
        help_text=_("Retención ICA (cuenta 2368)"),
    )
    orden = models.IntegerField(
        default=1, verbose_name=_("Orden"), help_text=_("Orden del movimiento en el asiento")
    )

    class Meta(BaseModel.Meta):
        verbose_name = _("Movimiento Contable")
        verbose_name_plural = _("Movimientos Contables")
        ordering = ["asiento", "orden"]
        indexes = [
            models.Index(fields=["asiento", "orden"]),
            models.Index(fields=["cuenta"]),
            models.Index(fields=["cuenta_codigo"]),  # v3.0: índice para resolución directa
            models.Index(fields=["tipo_tercero", "tercero_id"]),
            models.Index(fields=["tercero_nit"]),
            models.Index(fields=["centro_costo_id"]),  # v3.0: índice para reportes por proyecto
        ]

    def __str__(self):
        cuenta_str = self.cuenta_codigo or (self.cuenta.codigo if self.cuenta else "?")
        return (
            f"{self.asiento.numero} - {cuenta_str} - {self.tercero_razon_social or 'Sin tercero'}"
        )


class PeriodoContable(BaseModel):
    """
    Periodo contable cerrado.

    WARNING: v2.60 Fase 3: Inmutabilidad de Periodos Cerrados
    - Una vez cerrado un periodo, no se pueden editar/anular documentos en ese rango de fechas
    - Bloquea edición/anulación de Facturas y Gastos en periodos cerrados
    """

    objects = PeriodoQuerySet.as_manager()

    ESTADO_CHOICES = [
        ("ABIERTO", _("Abierto")),
        ("CERRADO", _("Cerrado")),
    ]

    # WARNING: v2.61: UUID para lookup público en API
    uuid = models.UUIDField(
        default=uuid.uuid4,
        editable=False,
        unique=True,
        db_index=True,
        verbose_name=_("UUID"),
        help_text=_("Identificador único público para la API"),
    )

    periodo = models.CharField(
        max_length=7,
        verbose_name=_("Periodo (YYYY-MM)"),
        help_text=_("Formato: YYYY-MM (ej: 2024-01)"),
    )

    fecha_inicio = models.DateField(
        verbose_name=_("Fecha Inicio"), help_text=_("Primer día del periodo")
    )

    fecha_fin = models.DateField(verbose_name=_("Fecha Fin"), help_text=_("Último día del periodo"))

    estado = models.CharField(
        max_length=20,
        choices=ESTADO_CHOICES,
        default="ABIERTO",
        verbose_name=_("Estado"),
        help_text=_("ABIERTO: Permite ediciones. CERRADO: Bloquea ediciones/anulaciones."),
    )

    fecha_cierre = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_("Fecha de Cierre"),
        help_text=_("Fecha y hora en que se cerró el periodo"),
    )

    cerrado_por = models.ForeignKey(
        "perfil.Perfil",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="periodos_cerrados",
        verbose_name=_("Cerrado Por"),
        help_text=_("Usuario que cerró el periodo"),
    )

    observaciones = models.TextField(
        blank=True,
        null=True,
        verbose_name=_("Observaciones"),
        help_text=_("Notas sobre el cierre del periodo"),
    )

    class Meta(BaseModel.Meta):
        verbose_name = _("Periodo Contable")
        verbose_name_plural = _("Periodos Contables")
        ordering = ["-periodo"]
        unique_together = [["periodo"]]
        indexes = [
            models.Index(fields=["estado"]),
            models.Index(fields=["fecha_inicio", "fecha_fin"]),
        ]

    def __str__(self):
        return f"{self.periodo} - {self.get_estado_display()}"

    def esta_cerrado(self):
        """Verifica si el periodo está cerrado."""
        return self.estado == "CERRADO"

    def contiene_fecha(self, fecha):
        """
        Verifica si una fecha está dentro del rango del periodo.

        Args:
            fecha: datetime.date o datetime.datetime

        Returns:
            bool
        """
        if hasattr(fecha, "date"):
            fecha = fecha.date()
        return self.fecha_inicio <= fecha <= self.fecha_fin


class BitacoraPeriodo(BaseModel):
    """Quien cerro o reabrio un periodo, cuando y por que (auditoria contable CTB-03/10, 2026-11-27)."""

    ACCION_CHOICES = [
        ("CIERRE", _("Cierre")),
        ("REAPERTURA", _("Reapertura")),
        ("CIERRE_ANUAL", _("Cierre anual")),
        ("ANULA_ANUAL", _("Cierre anual eliminado")),
        ("APRUEBA_INFORME", _("Informe aprobado")),
        ("ANULA_INFORME", _("Aprobacion anulada")),
    ]

    periodo = models.ForeignKey(
        "PeriodoContable",
        on_delete=models.PROTECT,
        related_name="bitacora",
        verbose_name=_("Periodo"),
    )
    accion = models.CharField(max_length=15, choices=ACCION_CHOICES, verbose_name=_("Accion"))
    motivo = models.TextField(blank=True, default="", verbose_name=_("Motivo"))
    detalle = models.JSONField(blank=True, default=dict, verbose_name=_("Detalle"))
    usuario = models.ForeignKey(
        "perfil.Perfil",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("Usuario"),
    )

    class Meta(BaseModel.Meta):
        verbose_name = _("Bitacora de Periodo")
        verbose_name_plural = _("Bitacora de Periodos")
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.periodo_id} - {self.accion}"


# ============================================================================
# v3.0: INTEGRACIÓN CENTRALIZADA - Configuración Contable
# ============================================================================


class ReglaContable(BaseModel):
    """
    Regla de contabilización: mapea (tipo_transaccion + concepto) a cuenta PUC.

    Reemplaza el MAPEO_CUENTAS hardcoded. Permite customización sin tocar codigo.

    Ejemplo:
        tipo_transaccion='VENTA_FACTURA'
        concepto='INGRESO_PRINCIPAL'
        cuenta_codigo='413501'  # Ingresos por venta

    v3.0: Nueva en integración centralizada
    """

    tipo_transaccion = models.CharField(
        max_length=50,
        verbose_name=_("Tipo de Transacción"),
        help_text=_("Tipo de transacción (VENTA_FACTURA, COMPRA_GASTO, NOMINA_LIQUIDACION, etc.)"),
    )
    concepto = models.CharField(
        max_length=50,
        verbose_name=_("Concepto Económico"),
        help_text=_("Concepto económico (INGRESO_PRINCIPAL, AUXILIO_TRANSPORTE, etc.)"),
    )
    cuenta_codigo = models.CharField(
        max_length=20,
        verbose_name=_("Código de Cuenta PUC"),
        help_text=_("Código PUC de 6 dígitos (ej: 130505)"),
    )
    descripcion = models.TextField(
        blank=True,
        null=True,
        verbose_name=_("Descripción"),
        help_text=_("Descripción de la regla (para auditoría)"),
    )
    activo = models.BooleanField(
        default=True, verbose_name=_("Activo"), help_text=_("Indica si esta regla es vigente")
    )

    class Meta(BaseModel.Meta):
        verbose_name = _("Regla Contable")
        verbose_name_plural = _("Reglas Contables")
        ordering = ["tipo_transaccion", "concepto"]
        indexes = [
            models.Index(fields=["tipo_transaccion", "concepto", "activo"]),
            models.Index(fields=["cuenta_codigo"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["tipo_transaccion", "concepto"],
                condition=models.Q(activo=True),
                name="%(class)s_unique_tipo_concepto_activo",
                violation_error_message=_("Ya existe regla activa para este tipo + concepto"),
            )
        ]

    def __str__(self):
        return f"{self.tipo_transaccion} + {self.concepto} → {self.cuenta_codigo}"


class TarifaImpuesto(BaseModel):
    """
    Tarifa de impuesto/deducción con vigencia por fecha y exoneración.

    Reemplaza tasas hardcodeadas (IVA 19%, Retefuente 2.5%, etc.)
    Permite cambios retrospectivos (ej: IVA subió de 19% a 21% en fecha X)

    Exoneración (exonerado=True) se aplica cuando:
    - El salario < base_minima_uvt * SMMLV_vigente (art. 114-1 ET para parafiscales)
    - El tercero está en lista de exonerados

    v3.0: Nueva en integración centralizada
    """

    TIPO_CHOICES = [
        ("IVA", _("IVA")),
        ("RETEFUENTE", _("Retención en la Fuente")),
        ("RETEICA", _("Retención ICA")),
        ("RETEIVA", _("Retención IVA")),
        ("SALUD_EMPLEADO", _("Aporte Salud Empleado")),
        ("PENSION_EMPLEADO", _("Aporte Pensión Empleado")),
        ("SALUD_PATRONAL", _("Aporte Salud Patronal")),
        ("PENSION_PATRONAL", _("Aporte Pensión Patronal")),
        ("ARL", _("Seguro ARL")),
        ("CAJA", _("Caja de Compensación")),
        ("ICBF", _("ICBF")),
        ("SENA", _("SENA")),
        ("CESANTIAS", _("Cesantías")),
        ("PRIMA_SERVICIOS", _("Prima de Servicios")),
        ("VACACIONES", _("Vacaciones")),
        ("INTERESES_CESANTIAS", _("Intereses sobre Cesantías")),
    ]

    tipo = models.CharField(
        max_length=50,
        choices=TIPO_CHOICES,
        verbose_name=_("Tipo de Impuesto/Deducción"),
        help_text=_("Clasificación del impuesto o deducción"),
    )
    valor_porcentaje = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        verbose_name=_("Valor %"),
        help_text=_("Tasa en porcentaje (ej: 19.00 para 19% IVA)"),
    )
    fecha_inicio = models.DateField(
        verbose_name=_("Fecha Inicio Vigencia"), help_text=_("Desde cuándo rige esta tarifa")
    )
    fecha_fin = models.DateField(
        blank=True,
        null=True,
        verbose_name=_("Fecha Fin Vigencia"),
        help_text=_("Hasta cuándo rige. NULL = abierta (vigente indefinidamente)"),
    )
    vigente = models.BooleanField(
        default=True, verbose_name=_("Vigente"), help_text=_("Indica si esta tarifa está activa")
    )
    exonerado = models.BooleanField(
        default=False,
        verbose_name=_("Puede ser Exonerado"),
        help_text=_("Si aplica art. 114-1 ET (parafiscales <10 SMMLV)"),
    )
    base_minima_uvt = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("0"),
        verbose_name=_("Base Mínima en UVT"),
        help_text=_(
            "Umbral UVT para exoneración (ej: 10 para <10 SMMLV). 0 = no aplica exoneración."
        ),
    )

    class Meta(BaseModel.Meta):
        verbose_name = _("Tarifa de Impuesto")
        verbose_name_plural = _("Tarifas de Impuesto")
        ordering = ["tipo", "-fecha_inicio"]
        indexes = [
            models.Index(fields=["tipo", "fecha_inicio", "vigente"]),
            models.Index(fields=["tipo", "fecha_inicio", "fecha_fin"]),
        ]

    def __str__(self):
        fecha_str = f"{self.fecha_inicio}"
        if self.fecha_fin:
            fecha_str += f" — {self.fecha_fin}"
        else:
            fecha_str += " — ∞"
        return f"{self.tipo} {self.valor_porcentaje}% ({fecha_str})"

    def vigente_en(self, fecha):
        """Verifica si la tarifa está vigente en una fecha específica."""
        if not self.vigente:
            return False
        if fecha < self.fecha_inicio:
            return False
        return not (self.fecha_fin and fecha > self.fecha_fin)


# ============================================================================
# RETENCIONES - Pull Model desde Facturas/Gastos/etc.
# ============================================================================


class ConfiguracionRetenciones(BaseModel):
    """
    Configuración de retenciones por tercero y naturaleza de transacción.

    WARNING: Pull Model - Cada tercero puede tener diferentes tasas de retención
    según su perfil fiscal (NIT específico o por defecto del tipo de tercero).

    Estructura:
    - Si nit_tercero está definido: aplica a ese tercero específico
    - Si nit_tercero es nulo: aplica como default para tipo_tercero

    Ejemplo:
    - ConfiguracionRetenciones(tipo_tercero='CLIENTE', nit_tercero='800123456', tipo_retencion='RETEFUENTE', porcentaje=3.5)
    - ConfiguracionRetenciones(tipo_tercero='CLIENTE', nit_tercero=None, tipo_retencion='RETEFUENTE', porcentaje=0.0)
    """

    TIPO_TERCERO_CHOICES = [
        ("CLIENTE", _("Cliente")),
        ("PROVEEDOR", _("Proveedor")),
        ("EMPLEADO", _("Empleado")),
    ]

    TIPO_RETENCION_CHOICES = [
        ("RETEFUENTE", _("Retención en la Fuente")),
        ("RETEICA", _("Retención ICA")),
        ("RETEIVA", _("Retención IVA")),
    ]

    NATURALEZA_CHOICES = [
        ("VENTA", _("Venta (Invoice)")),
        ("COMPRA", _("Compra (PO)")),
    ]

    # WARNING: [ARQ-A1] UUID para lookup público (no expone PK interno) — AGENTS.md §25
    uuid = models.UUIDField(
        default=uuid.uuid4,
        editable=False,
        unique=True,
        db_index=True,
        verbose_name=_("UUID"),
        help_text=_("Identificador único público para la API"),
    )
    tipo_tercero = models.CharField(
        max_length=20,
        choices=TIPO_TERCERO_CHOICES,
        verbose_name=_("Tipo de Tercero"),
        help_text=_("Clasificación del tercero (cliente, proveedor, empleado)"),
    )
    nit_tercero = models.CharField(
        max_length=20,
        null=True,
        blank=True,
        verbose_name=_("NIT del Tercero"),
        help_text=_("Si está definido, aplica solo a este tercero. Si es nulo, es el default."),
    )
    tipo_retencion = models.CharField(
        max_length=20,
        choices=TIPO_RETENCION_CHOICES,
        verbose_name=_("Tipo de Retención"),
        help_text=_("Tipo de retención a aplicar (Retefuente, ReteICA, ReteIVA)"),
    )
    porcentaje_por_defecto = models.DecimalField(
        max_digits=6,
        decimal_places=3,  # reteICA en por mil: 9,66 x mil = 0,966 %
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
        verbose_name=_("Porcentaje por Defecto"),
        help_text=_("Porcentaje de retención a aplicar (0.00 para no retener)"),
    )
    cuenta_retencion = models.ForeignKey(
        "CuentaContable",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name=_("Cuenta de Retención"),
        help_text=_("Cuenta contable donde se registra esta retención (ej: Retenciones por Pagar)"),
    )
    activa = models.BooleanField(
        default=True,
        verbose_name=_("Activa"),
        help_text=_("Si está inactiva, no se aplica en nuevas transacciones"),
    )
    naturaleza = models.CharField(
        max_length=20,
        choices=NATURALEZA_CHOICES,
        default="VENTA",
        verbose_name=_("Naturaleza de Transacción"),
        help_text=_("Contexto de la transacción (venta o compra)"),
    )

    class Meta(BaseModel.Meta):
        verbose_name = _("Configuración de Retención")
        verbose_name_plural = _("Configuraciones de Retención")
        ordering = ["tipo_tercero", "nit_tercero", "tipo_retencion"]
        indexes = [
            models.Index(fields=["tipo_tercero", "nit_tercero", "tipo_retencion"]),
            models.Index(fields=["activa", "tipo_retencion"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["tipo_tercero", "nit_tercero", "tipo_retencion", "naturaleza"],
                name="unique_config_retencion",
                condition=models.Q(activa=True),
            ),
        ]

    def __str__(self):
        tercero = self.nit_tercero or f"Default {self.tipo_tercero}"
        return f"{self.tipo_retencion} ({tercero}): {self.porcentaje_por_defecto}%"


class Retencion(BaseModel):
    """
    Registro de retención aplicada a un documento (Factura, NotaCredito, Gasto, etc.).

    WARNING: Pull Model - Las retenciones se registran aquí (en Contabilidad) cuando:
    1. Un documento es importado (factura XML)
    2. Un usuario ingresa/edita un documento
    3. Contabilidad procesa la integración

    Responsabilidades:
    - Guardar el monto y porcentaje de cada retención
    - Asociar a documento origen (Factura, Gasto, etc.)
    - Vincular a AsientoContable cuando se contabiliza
    - Permitir reversión en notas de crédito

    Integridad:
    - Cada retención está asociada exactamente a un documento origen
    - Múltiples retenciones (RETEFUENTE + RETEICA + RETEIVA) pueden existir para el mismo documento
    """

    TIPO_RETENCION_CHOICES = [
        ("RETEFUENTE", _("Retención en la Fuente")),
        ("RETEICA", _("Retención ICA")),
        ("RETEIVA", _("Retención IVA")),
    ]

    # Conceptos de la retención en la fuente (renglones del F-350 y de la exógena). Catálogo corto y editable
    # por el contador: la tarifa sola no identifica el concepto (el 4% sirve para servicios y para otros).
    CONCEPTO_RETENCION_CHOICES = [
        ("HONORARIOS", _("Honorarios")),
        ("COMISIONES", _("Comisiones")),
        ("SERVICIOS", _("Servicios")),
        ("ARRENDAMIENTOS", _("Arrendamientos")),
        ("COMPRAS", _("Compras")),
        ("OTROS", _("Otros pagos sujetos a retención")),
    ]

    # Identificador de retención
    uuid = models.UUIDField(
        default=uuid.uuid4,
        unique=True,
        editable=False,
        verbose_name=_("UUID"),
        help_text=_("Identificador único de la retención"),
    )

    # Tipo de retención
    tipo = models.CharField(
        max_length=20,
        choices=TIPO_RETENCION_CHOICES,
        verbose_name=_("Tipo de Retención"),
        help_text=_("RETEFUENTE, RETEICA o RETEIVA"),
    )

    concepto = models.CharField(
        max_length=20,
        choices=CONCEPTO_RETENCION_CHOICES,
        blank=True,
        default="",
        verbose_name=_("Concepto"),
        help_text=_(
            "Concepto de la retención en la fuente (honorarios, servicios, compras...). "
            "Vacío = sin clasificar; solo aplica a RETEFUENTE."
        ),
    )

    concepto = models.CharField(
        max_length=20,
        choices=CONCEPTO_RETENCION_CHOICES,
        blank=True,
        default="",
        verbose_name=_("Concepto"),
        help_text=_(
            "Concepto de la retención en la fuente (honorarios, servicios, compras...). "
            "Vacío = sin clasificar; solo aplica a RETEFUENTE."
        ),
    )

    # Cálculo
    porcentaje = models.DecimalField(
        max_digits=6,
        decimal_places=3,  # reteICA en por mil: 9,66 x mil = 0,966 %
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
        verbose_name=_("Porcentaje Aplicado"),
        help_text=_("Porcentaje usado para calcular el monto"),
    )
    base = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
        verbose_name=_("Base de Cálculo"),
        help_text=_("Base sobre la cual se calculó la retención"),
    )
    monto = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
        verbose_name=_("Monto de Retención"),
        help_text=_("Monto total retenido"),
    )

    # Documento origen (Pull Model - referencia a documento en otra app)
    documento_origen_app = models.CharField(
        max_length=50,
        verbose_name=_("Aplicación Origen"),
        help_text=_("Nombre de la app donde se originó (ej: facturas, gastos, inventario)"),
    )
    documento_origen_modelo = models.CharField(
        max_length=50,
        verbose_name=_("Modelo Origen"),
        help_text=_("Nombre del modelo (ej: Factura, NotaCredito, ItemFactura, DocumentoSoporte)"),
    )
    documento_origen_id = models.PositiveIntegerField(
        verbose_name=_("ID del Documento Origen"),
        help_text=_("ID del documento en la tabla origen"),
    )

    # Vinculación contable
    asiento_contable = models.ForeignKey(
        "AsientoContable",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="retenciones",
        verbose_name=_("Asiento Contable"),
        help_text=_("Asiento contable donde se registró esta retención"),
    )

    # Configuración aplicada
    configuracion = models.ForeignKey(
        "ConfiguracionRetenciones",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name=_("Configuración Aplicada"),
        help_text=_("Configuración de retención que se usó para este cálculo"),
    )

    naturaleza = models.CharField(
        max_length=10,
        choices=[("VENTA", _("Venta")), ("COMPRA", _("Compra"))],
        default="VENTA",
        verbose_name=_("Naturaleza"),
        help_text=_("VENTA: retencion requerida por el cliente. COMPRA: retenida al proveedor."),
    )
    reversada = models.BooleanField(
        default=False,
        verbose_name=_("Reversada"),
        help_text=_("Si True, esta retención fue reversada por nota de crédito"),
    )
    retencion_reversada_por = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reversales",
        verbose_name=_("Retención Reversada Por"),
        help_text=_("Si está reversada, apunta a la retención que la reversa"),
    )
    notas = models.TextField(
        blank=True,
        default="",
        verbose_name=_("Notas"),
        help_text=_("Notas sobre la retención (auditoría)"),
    )

    class Meta(BaseModel.Meta):
        verbose_name = _("Retención")
        verbose_name_plural = _("Retenciones")
        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=["documento_origen_app", "documento_origen_modelo", "documento_origen_id"]
            ),
            models.Index(fields=["tipo", "reversada"]),
            models.Index(fields=["naturaleza"]),
            models.Index(fields=["asiento_contable"]),
        ]
        constraints = [
            # REM P0-03 (docs/remediation/REM-P0-03.md): antes de esta
            # correccion, Retencion no tenia ninguna proteccion contra
            # duplicados (ni constraint de BD ni chequeo de aplicacion) --
            # un retry/doble-click/reprocesamiento de
            # crear_retenciones_desde_dict() podia duplicar silenciosamente
            # el monto de retencion de un documento. La clave real (docstring
            # de este modelo: "Multiples retenciones (RETEFUENTE+RETEICA+
            # RETEIVA) pueden existir para el mismo documento") es
            # documento_origen + tipo, NO solo documento_origen. Se excluyen
            # las filas reversada=True porque reversar_retencion() crea una
            # SEGUNDA fila con el mismo documento_origen+tipo cuando no se
            # pasa un documento_reversada_id distinto (reversal "in place")
            # -- es una reversa legitima, no un duplicado. documento_origen_id
            # se excluye cuando es 0 (sentinel de "sin origen real", nunca
            # una clave de negocio valida).
            models.UniqueConstraint(
                fields=[
                    "documento_origen_app",
                    "documento_origen_modelo",
                    "documento_origen_id",
                    "tipo",
                ],
                condition=models.Q(reversada=False) & ~models.Q(documento_origen_id=0),
                name="uniq_retencion_documento_origen_tipo_activa",
            ),
        ]

    def __str__(self):
        reversada = "(REVERSADA)" if self.reversada else ""
        doc = f"{self.documento_origen_modelo}#{self.documento_origen_id}"
        return f"{self.tipo}: ${self.monto} en {doc} {reversada}"

    def calcular_monto(self):
        """Recalcula el monto basado en porcentaje y base."""
        self.monto = (self.base * self.porcentaje) / Decimal("100")
        return self.monto


# ============================================================================
# CHOICES Motor de Plantillas Contables (Fase 3)
# ============================================================================

TIPO_MOTOR_CHOICES = [
    ("VENTA", _("Venta")),
    ("COMPRA", _("Compra")),
    ("GASTO", _("Gasto")),
    ("NOMINA", _("Nomina")),
]

NATURALEZA_LINEA_CHOICES = [
    ("DEBE", _("Debe")),
    ("HABER", _("Haber")),
]

ORIGEN_VALOR_CHOICES = [
    ("SALDO_BASE", _("Saldo Base / Subtotal")),
    ("IVA_GENERADO", _("IVA Generado")),
    ("IVA_DESCONTABLE", _("IVA Descontable")),
    ("RETEFUENTE", _("Retencion en la Fuente")),
    ("RETEICA", _("Retencion ICA")),
    ("RETEIVA", _("Retencion IVA")),
    ("TOTAL_DOCUMENTO", _("Total Neto del Documento")),
]


class PlantillaContable(BaseModel):
    """
    Plantilla contable con doble modo de operacion:
    - Modo Resolver (backward compat): regla + cuenta_debe_codigo + cuenta_credito_codigo
    - Motor Fase 3: tipo_transaccion + lineas (LineaPlantilla) con partida doble completa
    """

    uuid = models.UUIDField(
        default=uuid.uuid4,
        editable=False,
        unique=True,
        db_index=True,
        verbose_name=_("UUID"),
    )
    # -- Modo Resolver (backward compat con resolver.py) --
    regla = models.ForeignKey(
        "ReglaContable",
        on_delete=models.CASCADE,
        related_name="plantillas",
        null=True,
        blank=True,
        verbose_name=_("Regla Contable"),
        help_text=_("Regla contable asociada (modo resolver legacy)"),
    )
    cuenta_debe_codigo = models.CharField(
        max_length=20,
        null=True,
        blank=True,
        verbose_name=_("Codigo Cuenta Debito"),
        help_text=_("Codigo PUC para el DEBE (modo resolver legacy)"),
    )
    cuenta_credito_codigo = models.CharField(
        max_length=20,
        null=True,
        blank=True,
        verbose_name=_("Codigo Cuenta Credito"),
        help_text=_("Codigo PUC para el HABER (modo resolver legacy)"),
    )
    activo = models.BooleanField(
        default=True, verbose_name=_("Activo"), help_text=_("Indica si esta plantilla esta activa")
    )

    # -- Motor de Plantillas Fase 3 --
    nombre = models.CharField(
        max_length=100,
        null=True,
        blank=True,
        verbose_name=_("Nombre"),
        help_text=_("Nombre descriptivo (ej: Venta Facturas Electronicas)"),
    )
    tipo_transaccion = models.CharField(
        max_length=20,
        choices=TIPO_MOTOR_CHOICES,
        null=True,
        blank=True,
        verbose_name=_("Tipo de Transaccion"),
        help_text=_("Tipo de documento que usa esta plantilla: VENTA, COMPRA, GASTO o NOMINA"),
    )
    clase = models.CharField(
        max_length=60,
        blank=True,
        default="",
        verbose_name=_("Clase de documento"),
        help_text=_(
            "Subtipo dentro del tipo (ej: Arriendo, PILA, Compra de inventario). "
            "Permite una plantilla activa por cada clase."
        ),
    )

    class Meta(BaseModel.Meta):
        verbose_name = _("Plantilla Contable")
        verbose_name_plural = _("Plantillas Contables")
        constraints = [
            models.UniqueConstraint(
                fields=["regla"],
                condition=models.Q(activo=True) & models.Q(regla__isnull=False),
                name="%(class)s_unique_regla_activo",
            ),
            models.UniqueConstraint(
                fields=["tipo_transaccion", "clase"],
                condition=models.Q(activo=True) & models.Q(tipo_transaccion__isnull=False),
                name="%(class)s_unique_tipo_clase_activo",
            ),
        ]

    def __str__(self):
        if self.nombre:
            return f"Plantilla {self.nombre} [{self.tipo_transaccion}]"
        return f"Plantilla {self.regla} -> DEBE: {self.cuenta_debe_codigo}, HABER: {self.cuenta_credito_codigo}"


class LineaPlantilla(BaseModel):
    """
    Linea de una PlantillaContable que mapea un componente economico (origen_valor)
    a una CuentaContable con naturaleza DEBE/HABER.

    Motor Fase 3: el motor itera estas lineas para construir el asiento de partida
    doble sin hardcodear cuentas PUC.

    Ejemplo de configuracion VENTA:
        origen_valor=SALDO_BASE,    naturaleza=DEBE  -> 130505 (CxC Clientes)
        origen_valor=SALDO_BASE,    naturaleza=HABER -> 413505 (Ingresos Ventas)
        origen_valor=IVA_GENERADO,  naturaleza=HABER -> 240805 (IVA por Pagar)
        origen_valor=RETEFUENTE,    naturaleza=DEBE  -> 236505 (Ret. Fuente x Pagar)
    """

    uuid = models.UUIDField(
        default=uuid.uuid4,
        editable=False,
        unique=True,
        db_index=True,
        verbose_name=_("UUID"),
    )
    plantilla = models.ForeignKey(
        "PlantillaContable",
        on_delete=models.CASCADE,
        related_name="lineas",
        verbose_name=_("Plantilla Contable"),
    )
    cuenta_contable = models.ForeignKey(
        "CuentaContable",
        on_delete=models.PROTECT,
        verbose_name=_("Cuenta Contable"),
        help_text=_("Cuenta PUC nivel 6 para este movimiento"),
    )
    naturaleza = models.CharField(
        max_length=5,
        choices=NATURALEZA_LINEA_CHOICES,
        verbose_name=_("Naturaleza"),
        help_text=_("DEBE o HABER"),
    )
    origen_valor = models.CharField(
        max_length=30,
        choices=ORIGEN_VALOR_CHOICES,
        verbose_name=_("Origen del Valor"),
        help_text=_("Componente economico del documento que alimenta esta cuenta"),
    )
    porcentaje_aplicar = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal("100.00"),
        validators=[MinValueValidator(Decimal("0.01"))],
        verbose_name=_("Porcentaje a Aplicar"),
        help_text=_("100 = valor completo, 50 = la mitad del componente"),
    )
    orden = models.PositiveSmallIntegerField(
        default=1, verbose_name=_("Orden"), help_text=_("Orden de aparicion en el asiento generado")
    )
    descripcion = models.CharField(
        max_length=200,
        blank=True,
        default="",
        verbose_name=_("Descripcion"),
        help_text=_("Descripcion que aparece en el MovimientoContable"),
    )

    class Meta(BaseModel.Meta):
        verbose_name = _("Linea de Plantilla")
        verbose_name_plural = _("Lineas de Plantilla")
        ordering = ["plantilla", "orden"]

    def __str__(self):
        return (
            f"{self.plantilla} | {self.origen_valor} -> {self.cuenta_contable} [{self.naturaleza}]"
        )


class ImpuestoDocumento(BaseModel):
    """
    Registro de impuestos aplicados a nivel de documento con trazabilidad polimorfica.
    """

    objects = LineaQuerySet.as_manager()

    asiento = models.ForeignKey(
        "AsientoContable",
        on_delete=models.CASCADE,
        related_name="impuestos_documento",
        verbose_name=_("Asiento Contable"),
        help_text=_("Asiento contable asociado"),
    )
    tipo = models.CharField(
        max_length=50,
        verbose_name=_("Tipo de Impuesto"),
        help_text=_("Tipo de impuesto (ej. IVA, RETEFUENTE)"),
    )
    base = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
        verbose_name=_("Base Imponible"),
        help_text=_("Base sobre la cual se calcula el impuesto"),
    )
    porcentaje = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
        verbose_name=_("Porcentaje"),
        help_text=_("Porcentaje aplicado"),
    )
    valor = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
        verbose_name=_("Valor"),
        help_text=_("Valor calculado del impuesto"),
    )
    cuenta_codigo = models.CharField(
        max_length=20,
        null=True,
        blank=True,
        verbose_name=_("Codigo Cuenta"),
        help_text=_("Codigo de la cuenta contable de impuesto"),
    )

    # Trazabilidad polimorfica
    documento_origen_app = models.CharField(
        max_length=50,
        verbose_name=_("Aplicacion Origen"),
        help_text=_("Nombre de la app donde se origino"),
    )
    documento_origen_modelo = models.CharField(
        max_length=50, verbose_name=_("Modelo Origen"), help_text=_("Nombre del modelo origen")
    )
    documento_origen_id = models.PositiveIntegerField(
        verbose_name=_("ID del Documento Origen"), help_text=_("ID del documento origen")
    )

    class Meta(BaseModel.Meta):
        verbose_name = _("Impuesto de Documento")
        verbose_name_plural = _("Impuestos de Documento")
        indexes = [
            models.Index(
                fields=["documento_origen_app", "documento_origen_modelo", "documento_origen_id"]
            ),
            models.Index(fields=["asiento"]),
        ]

    def __str__(self):
        return f"{self.tipo} ({self.porcentaje}%): {self.valor} - Asiento {self.asiento.id}"


# Storage privado de los soportes de los ajustes contables: NUNCA MEDIA_ROOT (nginx lo sirve sin autenticacion);
# solo se descargan por el endpoint autenticado de la API.
soportes_contables_storage = FileSystemStorage(location=str(settings.PRIVATE_MEDIA_ROOT))


def _soportes_contables_storage() -> FileSystemStorage:
    """Callable para el FileField: la migracion guarda la referencia y no la ruta absoluta."""
    return soportes_contables_storage


class SoporteContable(BaseModel):
    """
    Soporte exigido por un ajuste contable del plan de correccion de estados financieros (codigo SOP-xx).

    Un ajuste puede registrarse en el libro antes de tener su documento (decision del usuario 2026-11-23); el requisito
    queda PENDIENTE hasta que se sube al menos un archivo desde la pantalla de estados financieros.
    """

    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False, db_index=True)
    codigo = models.CharField(_("Codigo"), max_length=20, unique=True)
    titulo = models.CharField(_("Soporte"), max_length=200)
    ajuste = models.TextField(_("Ajuste registrado en el libro"), blank=True, default="")
    valor = models.DecimalField(_("Valor"), max_digits=15, decimal_places=2, null=True, blank=True)
    requerido = models.TextField(_("Documentos que se deben subir"), blank=True, default="")
    orden = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["orden", "codigo"]
        verbose_name = _("Soporte contable")
        verbose_name_plural = _("Soportes contables")

    def __str__(self):
        return f"{self.codigo} - {self.titulo}"

    @property
    def estado(self) -> str:
        return "CARGADO" if self.archivos.exists() else "PENDIENTE"


class SoporteContableArchivo(BaseModel):
    """Archivo subido como soporte de un `SoporteContable` (varios por soporte; no se borra fisicamente)."""

    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False, db_index=True)
    soporte = models.ForeignKey(
        SoporteContable,
        on_delete=models.CASCADE,
        related_name="archivos",
        verbose_name=_("Soporte"),
    )
    archivo = models.FileField(
        _("Archivo"), upload_to="contabilidad/soportes/%Y/%m/", storage=_soportes_contables_storage
    )
    nombre = models.CharField(_("Nombre"), max_length=255, blank=True, default="")
    observaciones = models.TextField(_("Observaciones"), blank=True, default="")
    subido_por = models.ForeignKey(
        "perfil.Perfil",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("Subido por"),
    )

    class Meta:
        ordering = ["-created_at"]
        verbose_name = _("Archivo de soporte contable")
        verbose_name_plural = _("Archivos de soporte contable")

    def __str__(self):
        return self.nombre or self.archivo.name


class PagoConFondos(BaseModel):
    """
    Parte de un pago que NO salio del banco: se hizo con fondos de la empresa entregados antes a una persona
    (p. ej. trasladados a su Nequi). El traslado es otro asiento (fondos / banco); al contabilizar el
    documento, esa parte acredita la cuenta de fondos (concepto FONDOS_ENTREGADOS) y no la de bancos.
    Queda guardado aparte para que el asiento se pueda eliminar y generar de nuevo desde su documento.
    """

    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False, db_index=True)
    documento_app = models.CharField(_("App del documento"), max_length=50)
    documento_modelo = models.CharField(_("Modelo del documento"), max_length=50)
    documento_id = models.PositiveIntegerField(_("Id del documento"))
    monto = models.DecimalField(_("Valor pagado con los fondos"), max_digits=15, decimal_places=2)
    tercero_nit = models.CharField(_("NIT de quien tiene los fondos"), max_length=30)
    tercero_razon_social = models.CharField(_("Quien tiene los fondos"), max_length=255)
    motivo = models.TextField(_("Soporte"))
    registrado_por = models.ForeignKey(
        "perfil.Perfil",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("Registrado por"),
    )

    class Meta:
        ordering = ["documento_app", "documento_modelo", "documento_id"]
        verbose_name = _("Pago con fondos entregados")
        verbose_name_plural = _("Pagos con fondos entregados")
        constraints = [
            models.UniqueConstraint(
                fields=["documento_app", "documento_modelo", "documento_id"],
                name="uniq_pago_con_fondos_documento",
            ),
            models.CheckConstraint(
                condition=models.Q(monto__gt=0), name="pago_con_fondos_monto_positivo"
            ),
        ]

    def __str__(self):
        return f"{self.documento_modelo} {self.documento_id}: {self.monto} de {self.tercero_razon_social}"


class FichaActivoFijo(BaseModel):
    """
    Datos contables de un activo fijo del inventario (plan de auditoria, fase 7.1). Ningun campo se supone: lo
    que falta queda vacio y el auxiliar lo muestra como faltante. Guardarla no crea asientos.
    """

    class Origen(models.TextChoices):
        COMPRA = "COMPRA", _("Compra")
        FINANCIADO = "FINANCIADO", _("Compra financiada")
        LEASING = "LEASING", _("Leasing")
        APORTE = "APORTE", _("Aporte en especie")
        SALDO_INICIAL = "SALDO_INICIAL", _("Saldo inicial")
        OTRO = "OTRO", _("Otra adquisición no monetaria")

    class Metodo(models.TextChoices):
        LINEA_RECTA = "LINEA_RECTA", _("Línea recta")

    activo = models.OneToOneField(
        "inventario.ActivoFijo", on_delete=models.PROTECT, related_name="ficha_contable"
    )
    cuenta_costo = models.CharField(_("Cuenta del costo"), max_length=20, blank=True)
    origen = models.CharField(_("Origen"), max_length=20, choices=Origen.choices, blank=True)
    proveedor_nit = models.CharField(_("NIT del proveedor"), max_length=30, blank=True)
    proveedor_nombre = models.CharField(_("Proveedor"), max_length=255, blank=True)
    factura_numero = models.CharField(_("Factura o contrato"), max_length=80, blank=True)
    titularidad_verificada = models.BooleanField(_("Titularidad verificada"), default=False)
    soporte = models.CharField(_("Soporte"), max_length=300)
    vida_util_meses = models.PositiveIntegerField(_("Vida útil (meses)"), null=True, blank=True)
    valor_residual = models.DecimalField(
        _("Valor residual"), max_digits=15, decimal_places=2, null=True, blank=True
    )
    metodo = models.CharField(_("Método"), max_length=20, choices=Metodo.choices, blank=True)
    fecha_inicio_depreciacion = models.DateField(
        _("Inicio de la depreciación"), null=True, blank=True
    )

    class Meta:
        ordering = ["activo_id"]
        verbose_name = _("Ficha contable de activo fijo")
        verbose_name_plural = _("Fichas contables de activos fijos")

    def __str__(self):
        return f"Ficha del activo {self.activo_id}"


class BitacoraFichaActivo(BaseModel):
    """Cada guardado de una ficha: como quedo, por que y quien."""

    ficha = models.ForeignKey(FichaActivoFijo, on_delete=models.CASCADE, related_name="bitacora")
    datos = models.JSONField(_("Datos guardados"))
    motivo = models.CharField(_("Motivo"), max_length=300, blank=True)
    registrado_por = models.ForeignKey(
        "perfil.Perfil", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )

    class Meta:
        ordering = ["-created_at", "-id"]
        verbose_name = _("Bitácora de ficha de activo")
        verbose_name_plural = _("Bitácora de fichas de activos")

    def __str__(self):
        return f"Ficha {self.ficha_id}: {self.motivo}"


class ErrorIntegracion(BaseModel):
    """
    Por que no se contabilizo un documento en la ultima corrida del Modelo Pull (hallazgo H13-3 de la
    auditoria). La fila se borra sola en la corrida en que el documento deja de fallar.
    """

    extractor = models.CharField(_("Extractor"), max_length=60)
    documento_origen_app = models.CharField(_("App de origen"), max_length=50)
    documento_origen_modelo = models.CharField(_("Modelo de origen"), max_length=100)
    documento_origen_id = models.PositiveBigIntegerField(_("Id de origen"))
    numero = models.CharField(_("Numero del documento"), max_length=120, blank=True)
    motivo = models.TextField(_("Motivo"))

    class Meta(BaseModel.Meta):
        verbose_name = _("Error de integracion")
        verbose_name_plural = _("Errores de integracion")
        ordering = ["extractor", "numero", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=[
                    "extractor",
                    "documento_origen_app",
                    "documento_origen_modelo",
                    "documento_origen_id",
                ],
                name="contab_error_integracion_documento_unico",
            )
        ]

    def __str__(self):
        return f"{self.extractor} {self.numero}: {self.motivo[:80]}"
