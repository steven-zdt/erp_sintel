import uuid as uuid_module
from decimal import Decimal

from django.core.validators import MinValueValidator
from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.core.models import BaseModel

MES_CHOICES = [
    (1, _("Enero")),
    (2, _("Febrero")),
    (3, _("Marzo")),
    (4, _("Abril")),
    (5, _("Mayo")),
    (6, _("Junio")),
    (7, _("Julio")),
    (8, _("Agosto")),
    (9, _("Septiembre")),
    (10, _("Octubre")),
    (11, _("Noviembre")),
    (12, _("Diciembre")),
]


class CuentaBancaria(BaseModel):
    uuid = models.UUIDField(default=uuid_module.uuid4, unique=True, db_index=True, editable=False)
    nombre = models.CharField(max_length=100, verbose_name=_("Nombre"))
    banco = models.CharField(max_length=100, verbose_name=_("Banco"))
    tipo = models.CharField(max_length=50, verbose_name=_("Tipo de Cuenta"))
    numero = models.CharField(max_length=50, verbose_name=_("Numero de Cuenta"))
    # B-4 (docs/remediation/AUDIT_BASELINE_20260912.md): antes solo existia
    # hard-delete (bloqueado si tenia extractos). Mismo patron que
    # Proveedor.activo/Cliente.activo -- permite ocultar una cuenta con
    # historial sin borrarla.
    activo = models.BooleanField(default=True, verbose_name=_("Activo"))

    class Meta(BaseModel.Meta):
        db_table = "bancos_cuenta_bancaria"
        verbose_name = _("Cuenta Bancaria")
        verbose_name_plural = _("Cuentas Bancarias")
        indexes = [
            models.Index(fields=["numero"]),
            models.Index(fields=["activo"]),
        ]

    def __str__(self):
        return f"{self.nombre} - {self.numero}"


class ExtractoBancario(BaseModel):
    uuid = models.UUIDField(default=uuid_module.uuid4, unique=True, db_index=True, editable=False)
    cuenta = models.ForeignKey(
        CuentaBancaria,
        on_delete=models.CASCADE,
        related_name="extractos",
        verbose_name=_("Cuenta Bancaria"),
    )
    mes = models.IntegerField(choices=MES_CHOICES, verbose_name=_("Mes"))
    anio = models.IntegerField(verbose_name=_("Anio"))
    archivo_s3 = models.FileField(
        upload_to="bancos/", null=True, blank=True, verbose_name=_("Archivo de Extracto")
    )
    procesado = models.BooleanField(default=False, verbose_name=_("Procesado"))
    saldo_inicial = models.DecimalField(
        max_digits=15, decimal_places=2, default=0.00, verbose_name=_("Saldo Inicial")
    )
    saldo_final = models.DecimalField(
        max_digits=15, decimal_places=2, default=0.00, verbose_name=_("Saldo Final")
    )

    # BAN-11 (DT-SEDE-01): sede para KPIs por sede. Opcional -- si no se
    # asigna, el extracto aplica a todas las sedes (mismo criterio que
    # gastos.DocumentoSoporte.sede).
    sede = models.ForeignKey(
        "empresa.Sede",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="extractos_bancarios",
        verbose_name=_("Sede"),
        help_text=_(
            "Sede de la empresa a la que pertenece este extracto. "
            "Opcional -- si no se asigna aplica a toda la empresa."
        ),
        db_index=True,
    )

    class Meta(BaseModel.Meta):
        db_table = "bancos_extracto_bancario"
        verbose_name = _("Extracto Bancario")
        verbose_name_plural = _("Extractos Bancarios")
        constraints = [
            # REM P1-03 (docs/remediation/REM-P1-03.md): la clave natural ya
            # la usaba ExtractoBancarioCRUDService.crear_extracto() como
            # chequeo de aplicacion (.exists() antes de crear, con ventana
            # TOCTOU real bajo doble-submit concurrente) -- se agrega el
            # backstop real de BD con la misma clave, sin inventar una nueva.
            models.UniqueConstraint(
                fields=["cuenta", "anio", "mes"],
                name="uniq_extracto_bancario_cuenta_periodo",
            ),
        ]

    def __str__(self):
        return f"{self.cuenta.nombre} - {self.anio}/{self.mes:02d}"


class TransaccionBancaria(BaseModel):
    uuid = models.UUIDField(default=uuid_module.uuid4, unique=True, db_index=True, editable=False)
    extracto = models.ForeignKey(
        ExtractoBancario,
        on_delete=models.CASCADE,
        related_name="transacciones",
        verbose_name=_("Extracto Bancario"),
    )
    fecha = models.DateField(verbose_name=_("Fecha"))
    descripcion = models.TextField(verbose_name=_("Descripcion"))
    sucursal = models.CharField(max_length=100, null=True, blank=True, verbose_name=_("Sucursal"))
    dcto = models.CharField(max_length=50, null=True, blank=True, verbose_name=_("Documento"))
    valor = models.DecimalField(max_digits=15, decimal_places=2, verbose_name=_("Valor"))
    saldo = models.DecimalField(max_digits=15, decimal_places=2, verbose_name=_("Saldo"))

    # Conciliacion bancaria: soft references, no FK directa cross-app.
    factura_uuid = models.UUIDField(
        null=True,
        blank=True,
        db_index=True,
        verbose_name=_("UUID Factura"),
        help_text=_("Referencia soft a Factura asociada a esta transaccion."),
    )
    proveedor_uuid = models.UUIDField(
        null=True,
        blank=True,
        db_index=True,
        verbose_name=_("UUID Proveedor"),
        help_text=_("Referencia soft a Proveedor asociado a esta transaccion."),
    )
    cliente_uuid = models.UUIDField(
        null=True,
        blank=True,
        db_index=True,
        verbose_name=_("UUID Cliente"),
        help_text=_("Referencia soft a Cliente asociado a esta transaccion."),
    )
    conciliado = models.BooleanField(
        default=False,
        verbose_name=_("Conciliado"),
        help_text=_("True cuando la transaccion fue vinculada manualmente con un documento."),
    )
    notas_conciliacion = models.TextField(
        null=True,
        blank=True,
        verbose_name=_("Notas de Conciliacion"),
        help_text=_("Observaciones o comentarios sobre la conciliacion de esta transaccion."),
    )

    @property
    def tipo_movimiento(self):
        """DEBITO si valor < 0, CREDITO si valor >= 0."""
        return "DEBITO" if self.valor < Decimal("0") else "CREDITO"

    @property
    def monto(self):
        """Valor absoluto de la transaccion."""
        return abs(self.valor)

    class Meta(BaseModel.Meta):
        db_table = "bancos_transaccion_bancaria"
        verbose_name = _("Transaccion Bancaria")
        verbose_name_plural = _("Transacciones Bancarias")
        ordering = ["-fecha", "-created_at"]
        indexes = [
            models.Index(fields=["fecha"]),
        ]

    def __str__(self):
        return f"{self.fecha} - {self.descripcion[:30]} - {self.valor}"


class TipoReferenciaAplicacion(models.TextChoices):
    """Fase 5 (mision Bancos v3.0): tipos de concepto que puede aplicarse a
    un movimiento bancario. Lista ampliable -- OTRO/OTRO_INGRESO/OTRO_EGRESO
    existen deliberadamente para no bloquear el flujo cuando el concepto
    todavia no tiene un dominio propio integrado."""

    FACTURA_VENTA = "FACTURA_VENTA", _("Factura de Venta")
    FACTURA_COMPRA = "FACTURA_COMPRA", _("Factura de Compra")
    CARTERA = "CARTERA", _("Cartera (Cliente)")
    CUENTA_POR_PAGAR = "CUENTA_POR_PAGAR", _("Cuenta por Pagar (Proveedor)")
    GASTO = "GASTO", _("Gasto")
    NOMINA = "NOMINA", _("Nomina")
    IMPUESTO = "IMPUESTO", _("Impuesto")
    TRANSFERENCIA_INTERNA = "TRANSFERENCIA_INTERNA", _("Transferencia entre Cuentas Propias")
    ANTICIPO = "ANTICIPO", _("Anticipo")
    OTRO_INGRESO = "OTRO_INGRESO", _("Otro Ingreso")
    OTRO_EGRESO = "OTRO_EGRESO", _("Otro Egreso")
    AJUSTE = "AJUSTE", _("Ajuste")
    OTRO = "OTRO", _("Otro / Sin clasificar")


class OrigenMatchingAplicacion(models.TextChoices):
    MANUAL = "MANUAL", _("Manual")
    SUGERIDO = "SUGERIDO", _("Sugerido por el sistema")


class MovimientoBancarioAplicacion(BaseModel):
    """Fase 5 (mision Bancos v3.0): permite aplicar UN movimiento bancario a
    VARIOS conceptos/documentos (split de pagos, pagos combinados, etc.).

    Soft references (UUID) a otros dominios -- Bounded Context §18, igual
    que factura_uuid/proveedor_uuid/cliente_uuid en TransaccionBancaria. NO
    exige que referencia_uuid resuelva a una fila real: permite
    tipo_referencia=OTRO con referencia_uuid=None para clasificar/probar
    manualmente sin bloquear el flujo (Fase 30).

    NO dispara automaticamente el abono en Cartera (a diferencia del
    vinculo legado 1:1 en TransaccionBancaria.conciliar_transaccion(), que
    se mantiene intacto para compatibilidad -- ver AUDITORIA_FLUJO_COMPLETO.md
    v3.0 §5). Ese trigger sigue siendo responsabilidad exclusiva del path
    legado hasta que una fase posterior decida unificarlos.
    """

    uuid = models.UUIDField(default=uuid_module.uuid4, unique=True, db_index=True, editable=False)
    transaccion = models.ForeignKey(
        TransaccionBancaria,
        on_delete=models.CASCADE,
        related_name="aplicaciones",
        verbose_name=_("Transaccion Bancaria"),
    )
    tipo_referencia = models.CharField(
        max_length=30,
        choices=TipoReferenciaAplicacion.choices,
        verbose_name=_("Tipo de Referencia"),
    )
    referencia_uuid = models.UUIDField(
        null=True,
        blank=True,
        db_index=True,
        verbose_name=_("UUID Referencia"),
        help_text=_(
            "Soft ref al documento/concepto aplicado (Factura, Gasto, PeriodoNomina, etc.)."
        ),
    )
    tercero_tipo = models.CharField(
        max_length=20,
        null=True,
        blank=True,
        verbose_name=_("Tipo de Tercero"),
        help_text=_("CLIENTE | PROVEEDOR | EMPLEADO, cuando aplica."),
    )
    tercero_uuid = models.UUIDField(
        null=True,
        blank=True,
        db_index=True,
        verbose_name=_("UUID Tercero"),
    )
    monto_aplicado = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
        verbose_name=_("Monto Aplicado"),
    )
    fecha_aplicacion = models.DateField(verbose_name=_("Fecha de Aplicacion"))
    notas = models.TextField(null=True, blank=True, verbose_name=_("Notas"))
    origen_matching = models.CharField(
        max_length=20,
        choices=OrigenMatchingAplicacion.choices,
        default=OrigenMatchingAplicacion.MANUAL,
        verbose_name=_("Origen"),
    )
    confianza = models.DecimalField(
        max_digits=5,
        decimal_places=4,
        null=True,
        blank=True,
        verbose_name=_("Confianza del Matching"),
        help_text=_("Score 0-1 cuando origen_matching=SUGERIDO."),
    )

    class Meta(BaseModel.Meta):
        db_table = "bancos_movimiento_aplicacion"
        verbose_name = _("Aplicacion de Movimiento Bancario")
        verbose_name_plural = _("Aplicaciones de Movimientos Bancarios")
        ordering = ["-fecha_aplicacion", "-created_at"]
        indexes = [
            models.Index(fields=["tipo_referencia", "referencia_uuid"]),
        ]

    def __str__(self):
        return f"{self.tipo_referencia} - {self.monto_aplicado} ({self.transaccion_id})"


class SincronizacionBancaria(BaseModel):
    """
    Abono (o reversa) de un movimiento bancario que NO se pudo reflejar en Cartera/CxP.

    La conciliacion/aplicacion bancaria nunca se revierte por un problema de Cartera o CxP (decision DEUDA-C03), pero
    antes ese fallo solo quedaba en un log y los saldos podian divergir sin senal. Ahora cada fallo queda aqui como
    PENDIENTE, se ve en la UI de Bancos y se puede reintentar; al lograrlo pasa a RESUELTA.
    Auditoria bancos #1 (2026-10-24).
    """

    class Operacion(models.TextChoices):
        ABONO = "ABONO", _("Abono")
        REVERSA = "REVERSA", _("Reversa de abono")

    class Estado(models.TextChoices):
        PENDIENTE = "PENDIENTE", _("Pendiente")
        RESUELTA = "RESUELTA", _("Resuelta")

    uuid = models.UUIDField(default=uuid_module.uuid4, unique=True, db_index=True, editable=False)
    operacion = models.CharField(max_length=10, choices=Operacion.choices)
    factura_uuid = models.UUIDField(db_index=True)
    monto = models.DecimalField(max_digits=15, decimal_places=2)
    fecha = models.DateField(null=True, blank=True)
    motivo = models.CharField(max_length=255, blank=True, default="")
    estado = models.CharField(max_length=10, choices=Estado.choices, default=Estado.PENDIENTE)
    intentos = models.PositiveIntegerField(default=1)
    ultimo_error = models.CharField(max_length=500, blank=True, default="")
    resuelta_en = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = _("Sincronizacion bancaria")
        verbose_name_plural = _("Sincronizaciones bancarias")
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["estado", "-created_at"])]

    def __str__(self):
        return f"{self.operacion} {self.monto} factura {self.factura_uuid} ({self.estado})"


class SoportePagoCorreo(BaseModel):
    """
    Soporte de pago hallado en el buzon de correo (comprobante, desprendible, soporte de transferencia).

    Sirve para identificar de que cuenta salio o en cual entro un dinero y apoyar la conciliacion bancaria.
    Es unico por sha256 del adjunto (o del cuerpo) y NUNCA se borra: es la bandeja y la memoria de lo ya
    revisado, igual que la bandeja de facturas.
    """

    class Clase(models.TextChoices):
        COMPROBANTE_PAGO = "COMPROBANTE_PAGO", _("Comprobante de pago")
        DESPRENDIBLE = "DESPRENDIBLE", _("Desprendible de pago")
        SOPORTE_PAGO = "SOPORTE_PAGO", _("Soporte de pago")

    class Estado(models.TextChoices):
        PENDIENTE = "PENDIENTE", _("Pendiente de revisar")
        VINCULADO = "VINCULADO", _("Vinculado a un movimiento")
        IGNORADO = "IGNORADO", _("Ignorado")

    uuid = models.UUIDField(default=uuid_module.uuid4, unique=True, db_index=True, editable=False)
    sha256 = models.CharField(max_length=64, unique=True)
    buzon_uuid = models.UUIDField(null=True, blank=True, db_index=True)
    message_uid = models.BigIntegerField(null=True, blank=True, db_index=True)
    message_id_header = models.CharField(max_length=255, blank=True, default="")
    recibido_en = models.DateTimeField(null=True, blank=True, db_index=True)
    asunto = models.CharField(max_length=500, blank=True, default="")
    remitente = models.CharField(max_length=255, blank=True, default="")
    nombre_adjunto = models.CharField(max_length=255, blank=True, default="")
    clase = models.CharField(max_length=20, choices=Clase.choices)
    motivo_clasificacion = models.CharField(max_length=200, blank=True, default="")
    estado = models.CharField(
        max_length=12, choices=Estado.choices, default=Estado.PENDIENTE, db_index=True
    )

    # Datos leidos del documento (vacios si no se pudieron leer).
    banco = models.CharField(max_length=30, blank=True, default="")
    monto = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True)
    fecha_pago = models.DateField(null=True, blank=True, db_index=True)
    referencia = models.CharField(max_length=40, blank=True, default="")
    cuenta_origen = models.CharField(max_length=40, blank=True, default="")
    cuenta_destino = models.CharField(max_length=40, blank=True, default="")
    beneficiario = models.CharField(max_length=120, blank=True, default="")
    pagador = models.CharField(max_length=120, blank=True, default="")
    sentido = models.CharField(max_length=10, blank=True, default="")  # ENTRADA | SALIDA | ""
    facturas_referidas = models.CharField(max_length=120, blank=True, default="")
    documento_tercero = models.CharField(max_length=20, blank=True, default="")
    texto_resumen = models.TextField(blank=True, default="")

    # Conciliacion: la cuenta propia que el soporte permite identificar y el movimiento del extracto.
    cuenta_bancaria = models.ForeignKey(
        CuentaBancaria,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="soportes_correo",
    )
    transaccion = models.ForeignKey(
        TransaccionBancaria,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="soportes_correo",
    )

    class Meta(BaseModel.Meta):
        db_table = "bancos_soporte_pago_correo"
        verbose_name = _("Soporte de pago del correo")
        verbose_name_plural = _("Soportes de pago del correo")
        ordering = ["-recibido_en", "-id"]
        indexes = [models.Index(fields=["estado", "recibido_en"])]

    def __str__(self):
        return f"{self.get_clase_display()} {self.fecha_pago or ''} {self.monto or ''}"


class SoportesPagoBuzonEstado(BaseModel):
    """
    Cursor incremental (por buzon) de la busqueda de soportes de pago: igual patron que
    `facturas.MailInboxState`, pero propio de Bancos (cada app que lee el mismo buzon de
    `empresa.MailInboxConfig` avanza su propio cursor; no comparten progreso).

    `ultimo_uid_visto` NULL = nunca se ha escaneado este buzon para soportes de pago (desde
    cero). Si existe, una busqueda nueva sin `after_uid` explicito arranca despues de el: no
    vuelve a descargar ni reclasificar los correos ya revisados (sean o no un soporte).
    """

    mailbox_config = models.OneToOneField(
        "empresa.MailInboxConfig",
        on_delete=models.CASCADE,
        related_name="estado_soportes_pago",
        verbose_name=_("Buzon"),
    )
    ultimo_uid_visto = models.BigIntegerField(
        null=True, blank=True, verbose_name=_("Ultimo UID revisado")
    )
    ultima_busqueda_en = models.DateTimeField(
        null=True, blank=True, verbose_name=_("Ultima busqueda")
    )
    total_revisados = models.PositiveIntegerField(
        default=0, verbose_name=_("Total de correos revisados")
    )

    class Meta(BaseModel.Meta):
        db_table = "bancos_soportes_pago_buzon_estado"
        verbose_name = _("Estado de buzon para soportes de pago")
        verbose_name_plural = _("Estados de buzon para soportes de pago")

    def __str__(self):
        uid = self.ultimo_uid_visto if self.ultimo_uid_visto is not None else "NULL (sin escanear)"
        return f"SoportesPagoBuzonEstado(buzon={self.mailbox_config_id}, ultimo_uid={uid})"
