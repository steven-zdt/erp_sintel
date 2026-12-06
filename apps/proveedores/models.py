"""
Modelo de datos para el modulo Proveedores.

SSoT: AUDITORIA_FLUJO_PROVEEDORES.md
Herencia: BaseModel (created_at, updated_at)
UUID Lookup Field: AGENTS.md SS14
"""

import uuid

from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.db import models

from apps.core.models import BaseModel
from apps.proveedores.choices.ambito_plantilla import AMBITOS_PLANTILLA_PROVEEDOR

# Adjuntos de soportes de pago: privados (fuera de MEDIA_ROOT, que nginx sirve sin autenticacion);
# solo se entregan por un endpoint autenticado.
cxp_soportes_storage = FileSystemStorage(location=str(settings.PRIVATE_MEDIA_ROOT))


def _cxp_soportes_storage() -> FileSystemStorage:
    """Callable para el FileField: la migracion guarda esta referencia y no la ruta absoluta."""
    return cxp_soportes_storage


class PlantillaProveedor(BaseModel):
    """
    Plantilla de gobernanza de un tipo de persona (NATURAL / JURIDICA): que datos debe traer el
    proveedor, que documentos y regimenes admite y que retenciones puede declarar. Sus `parametros`
    (JSON, ver services/plantilla_parametros.py) se editan desde la UI sin tocar codigo.

    Una plantilla activa por ambito (GENERAL, NATURAL o JURIDICA). Duplicar crea una version nueva;
    cada proveedor guarda una copia (`Proveedor.plantilla_snapshot`), asi editarla no altera el historico.
    """

    uuid = models.UUIDField(default=uuid.uuid4, unique=True, db_index=True, editable=False)
    nombre = models.CharField(max_length=120)
    version = models.PositiveIntegerField(default=1)
    descripcion = models.TextField(blank=True, default="")
    ambito = models.CharField(max_length=10, choices=AMBITOS_PLANTILLA_PROVEEDOR, default="GENERAL")
    parametros = models.JSONField(default=dict)
    activa = models.BooleanField(default=False, db_index=True)
    vigente_desde = models.DateField(null=True, blank=True)

    class Meta:
        verbose_name = "Plantilla de proveedor"
        verbose_name_plural = "Plantillas de proveedor"
        ordering = ["-activa", "nombre", "-version"]
        constraints = [
            models.UniqueConstraint(
                fields=["nombre", "version"], name="uniq_plantilla_proveedor_nombre_version"
            ),
            models.UniqueConstraint(
                fields=["ambito"],
                condition=models.Q(activa=True),
                name="uniq_plantilla_proveedor_activa_por_ambito",
            ),
        ]

    def __str__(self):
        return f"{self.nombre} v{self.version}"


class Proveedor(BaseModel):
    """Proveedor / Acreedor bajo normativa fiscal colombiana."""

    TIPO_PERSONA = [
        ("NATURAL", "Persona natural"),
        ("JURIDICA", "Persona jurídica"),
    ]
    TIPO_DOCUMENTO = [
        ("NIT", "NIT"),
        ("CC", "Cédula de ciudadanía"),
        ("CE", "Cédula de extranjería"),
        ("PA", "Pasaporte"),
    ]
    REGIMEN = [
        ("SIMPLE", "Régimen Simple"),
        ("ORDINARIO", "Régimen Ordinario"),
        ("NO_RESP", "No responsable de IVA"),
    ]
    TIPO_CUENTA_BANCARIA = [
        ("AHORROS", "Ahorros"),
        ("CORRIENTE", "Corriente"),
    ]

    # --- UUID Lookup Field (AGENTS.md SS14) ---
    uuid = models.UUIDField(
        default=uuid.uuid4,
        unique=True,
        db_index=True,
        editable=False,
    )

    # --- Identificacion Legal ---
    tipo_persona = models.CharField(
        max_length=10,
        choices=TIPO_PERSONA,
        default="JURIDICA",
    )
    tipo_documento = models.CharField(
        max_length=5,
        choices=TIPO_DOCUMENTO,
        default="NIT",
    )
    numero_documento = models.CharField(
        max_length=32,
        help_text="Sin digito de verificacion",
    )
    digito_verificacion = models.CharField(
        max_length=1,
        blank=True,
        null=True,
    )
    razon_social = models.CharField(
        max_length=200,
        help_text="Nombre legal completo",
    )
    nombre_comercial = models.CharField(
        max_length=200,
        blank=True,
        help_text="Nombre de marca o fantasia",
    )

    # --- Tributario (Critico para Colombia) ---
    regimen_tributario = models.CharField(
        max_length=15,
        choices=REGIMEN,
        default="ORDINARIO",
    )
    actividad_economica_ciiu = models.CharField(
        max_length=10,
        blank=True,
        help_text="Codigo CIIU Principal",
    )
    ciiu_secundario = models.CharField(
        max_length=4, blank=True, help_text="Actividad secundaria (CIIU)"
    )
    otras_actividades_ciiu = models.CharField(
        max_length=64, blank=True, help_text="Otras actividades (CIIU separados por coma)"
    )
    responsable_iva = models.BooleanField(default=True)
    gran_contribuyente = models.BooleanField(default=False)
    autoretenedor = models.BooleanField(default=False)

    # --- Retenciones (v3.5.0) ---
    es_retenedor = models.BooleanField(
        default=False,
        verbose_name="Es Agente Retenedor",
    )
    aplica_retefuente = models.BooleanField(
        default=False,
        verbose_name="Aplica Retencion en la Fuente",
    )
    retefuente_porcentaje = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=0,
        verbose_name="Porcentaje Retefuente",
    )
    aplica_reteica = models.BooleanField(
        default=False,
        verbose_name="Aplica Retencion de ICA",
    )
    reteica_porcentaje = models.DecimalField(
        max_digits=5,
        decimal_places=3,
        default=0,
        verbose_name="Porcentaje ReteICA",
    )
    aplica_reteiva = models.BooleanField(
        default=False,
        verbose_name="Aplica Retencion de IVA",
    )
    reteiva_porcentaje = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=0,
        verbose_name="Porcentaje ReteIVA",
    )

    # --- Contacto y Ubicacion ---
    email_contacto = models.EmailField(blank=True)
    telefono_contacto = models.CharField(max_length=50, blank=True)
    direccion = models.CharField(max_length=255, blank=True)
    ciudad = models.CharField(max_length=100, blank=True)
    departamento = models.CharField(max_length=100, blank=True)
    codigo_postal = models.CharField(max_length=10, blank=True)
    telefono_alterno = models.CharField(max_length=50, blank=True, help_text="Segundo telefono")

    # --- Que le compramos (alinea al proveedor con cotizaciones, planeacion y requisiciones) ---
    # Lista de codigos de `apps.core.tipos_suministro` (MATERIALES, EQUIPOS, MANO_OBRA, OTROS). Vacia =
    # sin clasificar: nunca se infiere (regla «sin certeza no se asume»).
    tipos_suministro = models.JSONField(
        default=list,
        blank=True,
        help_text="Tipos de suministro del proveedor (materiales, equipos, mano de obra, otros).",
    )

    # --- Informacion Comercial ---
    plazo_pago_dias = models.PositiveIntegerField(
        default=30,
        help_text="Dias de credito estandar",
    )

    # --- Informacion Bancaria ---
    banco = models.CharField(max_length=100, blank=True)
    tipo_cuenta = models.CharField(
        max_length=20,
        choices=TIPO_CUENTA_BANCARIA,
        blank=True,
    )
    numero_cuenta = models.CharField(max_length=50, blank=True)

    # --- Contabilidad ---
    # Cuenta de gasto por defecto de las compras de este proveedor. La ReglaContable resuelve por
    # (tipo de documento, concepto) y no tiene dimension de tercero, asi que sin esto toda compra
    # cae en la cuenta generica de la plantilla (519595 "Otros Gastos Diversos") y hay que
    # reclasificarla a mano. El extractor de facturas la pasa como cuenta_hint del GASTO_GENERAL y
    # de su devolucion; vacia = se mantiene la plantilla/regla.
    cuenta_gasto_predeterminada = models.CharField(
        max_length=10,
        blank=True,
        default="",
        verbose_name="Cuenta de gasto predeterminada",
        help_text=(
            "Codigo PUC auxiliar al que se lleva el gasto de las compras de este proveedor. "
            "Si se deja vacio se usa la cuenta de la plantilla contable."
        ),
    )

    # --- Estado ---
    activo = models.BooleanField(default=True)
    observaciones = models.TextField(blank=True)

    # --- RUT (DIAN): resultado normalizado del servicio RUT Digest (PLAN_RUT_DIGEST.md) ---
    # El CIIU y el DV ya tienen su propia columna (actividad_economica_ciiu, digito_verificacion).
    datos_rut = models.JSONField(
        null=True, blank=True, help_text="Resultado normalizado del RUT (esquema 1.0)"
    )
    rut_verificado_en = models.DateTimeField(
        null=True, blank=True, help_text="Cuando se cargo el RUT"
    )

    # Gobernanza: plantilla con la que se registro el proveedor y copia congelada de sus reglas
    # (editar la plantilla no cambia lo ya creado). Nullable solo por los proveedores historicos.
    plantilla = models.ForeignKey(
        "proveedores.PlantillaProveedor",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="proveedores",
        verbose_name="Plantilla de gobernanza",
    )
    plantilla_snapshot = models.JSONField(null=True, blank=True, editable=False)

    class Meta:
        verbose_name = "Proveedor"
        verbose_name_plural = "Proveedores"
        ordering = ["razon_social"]
        constraints = [
            models.UniqueConstraint(
                fields=["tipo_documento", "numero_documento"],
                name="uniq_proveedor_documento",
            )
        ]
        indexes = [
            models.Index(fields=["activo"]),
            models.Index(fields=["numero_documento"]),
            models.Index(fields=["razon_social"]),
        ]

    def __str__(self):
        return f"{self.razon_social} ({self.numero_documento})"


class CuentasPagar(BaseModel):
    """
    Cuentas por pagar a proveedores.

    Registra el estado de pago de cada factura de compra emitida por un proveedor.
    Permite saber exactamente cuanto debe la empresa a cada proveedor.

    Bounded Context (AGENTS.md SS2):
    - factura_uuid es referencia blanda a la app Facturas (sin FK directa).
    - La lectura de datos de factura se hace via FacturaInterAppAPI.

    Reglas de negocio (calculadas en save()):
    - saldo = valor_total - valor_pagado
    - estado SIN_PAGO  → valor_pagado == 0
    - estado PARCIAL   → 0 < valor_pagado < valor_total
    - estado PAGADA    → valor_pagado >= valor_total
    """

    ESTADO_PAGO = [
        ("SIN_PAGO", "Sin pago"),
        ("PARCIAL", "Pago parcial"),
        ("PAGADA", "Pagada"),
    ]

    uuid = models.UUIDField(
        default=uuid.uuid4,
        unique=True,
        db_index=True,
        editable=False,
    )

    proveedor = models.ForeignKey(
        Proveedor,
        on_delete=models.CASCADE,
        related_name="cuentas_pagar",
        db_index=True,
        help_text="Proveedor acreedor de la deuda",
    )

    # --- Factura de origen (Bounded Context) ---
    numero_factura = models.CharField(
        max_length=50,
        help_text="Numero de factura de compra o documento equivalente",
    )
    # Referencia blanda — sin FK directa a app facturas
    factura_uuid = models.UUIDField(
        null=True,
        blank=True,
        db_index=True,
        help_text="UUID de la Factura COMPRA de origen (soft reference, sin FK).",
    )
    # Referencia blanda — sin FK directa a app compras. Poblado cuando la
    # CxP se genera automaticamente al aprobar una Orden de Compra que no
    # tiene (o todavia no tiene) una Factura electronica asociada -- ver
    # OrdenCompraBusinessService._sincronizar_cuenta_por_pagar().
    orden_compra_uuid = models.UUIDField(
        null=True,
        blank=True,
        db_index=True,
        help_text="UUID de la Orden de Compra de origen (soft reference, sin FK).",
    )
    fecha_emision = models.DateField(
        help_text="Fecha de expedicion de la factura de compra",
    )
    fecha_vencimiento = models.DateField(
        db_index=True,
        help_text="Fecha limite pactada para el pago",
    )

    # --- Control financiero ---
    valor_total = models.DecimalField(
        max_digits=18,
        decimal_places=2,
        help_text="Valor total de la factura incluyendo impuestos y retenciones",
    )
    valor_pagado = models.DecimalField(
        max_digits=18,
        decimal_places=2,
        default=0,
        help_text="Monto acumulado de abonos o pagos realizados",
    )
    saldo = models.DecimalField(
        max_digits=18,
        decimal_places=2,
        default=0,
        editable=False,
        help_text="Saldo remanente = valor_total - valor_pagado (calculado automaticamente)",
    )

    estado_pago = models.CharField(
        max_length=15,
        choices=ESTADO_PAGO,
        default="SIN_PAGO",
        db_index=True,
    )

    # CXP-008: el documento de origen (Orden de Compra o Factura de compra) se
    # anulo con esta obligacion todavia activa (saldo > 0). Flag aparte de
    # `estado_pago` a proposito -- no se reutiliza "PAGADA" (serial description
    # falsa: no se pago, se anulo) ni se agrega un 4o valor a ESTADO_PAGO (el
    # vocabulario SIN_PAGO/PARCIAL/PAGADA es compartido 1:1 con
    # Factura.EstadoPago en varios selectores de CuentasPagarSelector, que
    # asumen exactamente esos 3 valores). Puesto por
    # CuentasPagarBusinessService.anular_cuenta_pagar(); los agregados de
    # "deuda pendiente" (CuentasPagarSelector.resumen_por_empresa, qs_list)
    # excluyen anulada=True.
    anulada = models.BooleanField(
        default=False,
        db_index=True,
        help_text="El documento de origen (OC/Factura) se anulo con saldo pendiente.",
    )

    # Que se debe (decision del usuario 2026-11-12): una compra (factura/OC/manual) o un prestamo que un
    # socio le hizo a la empresa. El prestamo nace en Bancos (`PrestamoRecibidoService`, con el abono del
    # extracto) y su contabilidad va contra 235510 «Socios», no contra proveedores.
    class TipoDeuda(models.TextChoices):
        COMPRA = "COMPRA", "Compra"
        PRESTAMO_SOCIO = "PRESTAMO_SOCIO", "Prestamo de socio"

    tipo_deuda = models.CharField(
        max_length=20,
        choices=TipoDeuda.choices,
        default=TipoDeuda.COMPRA,
        db_index=True,
        help_text="COMPRA o PRESTAMO_SOCIO (prestamo de un socio a la empresa).",
    )

    # --- Trazabilidad del pago ---
    fecha_ultimo_pago = models.DateField(
        null=True,
        blank=True,
        help_text="Fecha del ultimo abono registrado",
    )
    referencia_pago = models.CharField(
        max_length=100,
        blank=True,
        help_text="Numero de comprobante o referencia del ultimo pago",
    )
    observaciones = models.TextField(blank=True)

    class Meta:
        verbose_name = "Cuentas por Pagar"
        verbose_name_plural = "Cuentas por Pagar"
        ordering = ["fecha_vencimiento", "numero_factura"]
        constraints = [
            models.UniqueConstraint(
                fields=["proveedor", "numero_factura"],
                name="uniq_cuentas_pagar_factura_proveedor",
            )
        ]
        indexes = [
            models.Index(fields=["estado_pago"]),
            models.Index(fields=["proveedor", "estado_pago"]),
            models.Index(fields=["numero_factura"]),
            models.Index(fields=["fecha_vencimiento"]),
            models.Index(fields=["factura_uuid"]),
            models.Index(fields=["orden_compra_uuid"]),
        ]

    def __str__(self):
        return f"Factura {self.numero_factura} — {self.proveedor.razon_social} — {self.estado_pago}"

    def save(self, *args, **kwargs):
        """
        Calcula saldo y actualiza estado_pago antes de persistir.
        AGENTS.md: logica minima de calculo en save() — sin efectos secundarios.
        """
        from decimal import Decimal

        # 1. Sanitizar valor_pagado primero (ANTES de calcular saldo)
        if self.valor_pagado is None or self.valor_pagado < Decimal("0"):
            self.valor_pagado = Decimal("0")

        # 2. Calcular saldo con valor_pagado ya sanitizado
        self.saldo = self.valor_total - self.valor_pagado

        # 3. Derivar estado segun saldos
        if self.valor_pagado == Decimal("0"):
            self.estado_pago = "SIN_PAGO"
        elif self.saldo <= Decimal("0"):
            self.saldo = Decimal("0")
            self.estado_pago = "PAGADA"
        else:
            self.estado_pago = "PARCIAL"

        super().save(*args, **kwargs)


class PagoProveedor(BaseModel):
    """
    Cada pago (o reverso) aplicado a una factura de compra: el hecho que Contabilidad lee
    (Modelo Pull, ExtractorPagosProveedor) para cancelar la cuenta por pagar contra el banco.

    `CuentasPagar.valor_pagado` sigue siendo el acumulado; este registro es el detalle con fecha.
    Un reverso (p. ej. se desconcilia un egreso del banco) es un registro con monto NEGATIVO.
    `contabilizar=False` deja el pago sin asiento (p. ej. facturas que ya estaban pagadas antes de
    usar el ERP y cuya fecha real no se conoce): el contador decide si se contabiliza luego.
    """

    ORIGENES = [
        ("MANUAL", "Pago o abono registrado a mano"),
        ("LOTE", "Pago rapido (una o varias facturas)"),
        ("BANCOS", "Conciliacion bancaria"),
        ("CORREO", "Comprobante hallado en el correo"),
        ("CAJA_MENOR", "Pago con el fondo de Caja Menor"),
    ]
    MEDIOS = [
        ("TRANSFERENCIA", "Transferencia"),
        ("CONSIGNACION", "Consignacion"),
        ("PSE", "PSE"),
        ("EFECTIVO", "Efectivo"),
        ("CHEQUE", "Cheque"),
        ("OTRO", "Otro"),
    ]
    ESTADOS = [
        ("CONFIRMADO", "Confirmado"),
        ("REVERSADO", "Reversado"),
    ]

    uuid = models.UUIDField(default=uuid.uuid4, editable=False, unique=True, db_index=True)
    cuenta_pagar = models.ForeignKey(
        CuentasPagar,
        on_delete=models.PROTECT,
        related_name="pagos",
        verbose_name="Cuenta por pagar",
    )
    fecha = models.DateField(help_text="Fecha en que se pago (la del asiento contable).")
    monto = models.DecimalField(
        max_digits=18,
        decimal_places=2,
        help_text="Valor pagado; negativo si es un reverso.",
    )
    origen = models.CharField(max_length=10, choices=ORIGENES, default="MANUAL")
    observaciones = models.CharField(max_length=300, blank=True, default="")
    contabilizar = models.BooleanField(
        default=True,
        help_text="Si es False, este pago no genera asiento contable.",
    )

    # Paridad con Cartera (2026-11-13, plan de CxP Entrega 1): cada fila es la APLICACION de un pago a
    # una obligacion; un pago que cubre varias facturas son varias filas con el mismo `grupo`. Un reverso
    # es una fila de monto negativo con `reversa_de`; el pago original queda REVERSADO.
    medio = models.CharField(max_length=15, choices=MEDIOS, blank=True, default="")
    referencia = models.CharField(max_length=60, blank=True, default="")
    estado = models.CharField(max_length=10, choices=ESTADOS, default="CONFIRMADO", db_index=True)
    grupo = models.UUIDField(
        null=True,
        blank=True,
        db_index=True,
        help_text="Agrupa las aplicaciones de un mismo pago realizado.",
    )
    valor_total_pago = models.DecimalField(
        max_digits=18,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Valor total del pago realizado (la suma de sus aplicaciones).",
    )
    registrado_por = models.ForeignKey(
        "perfil.Perfil",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="pagos_proveedor_registrados",
    )
    confirmado_por = models.ForeignKey(
        "perfil.Perfil",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="pagos_proveedor_confirmados",
    )
    confirmado_at = models.DateTimeField(null=True, blank=True)
    reversa_de = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="reversos",
        help_text="Si esta fila es un reverso, el pago que deshace.",
    )
    motivo_reverso = models.CharField(max_length=300, blank=True, default="")

    # Entrega 3 (decision D-P1, 2026-11-13): un pago cargado en lote desde el historico NO tiene un debito
    # bancario que lo respalde. Se conserva como pagado pero marcado; deja de estarlo cuando una persona lo
    # vincula a un debito del extracto (`PagoProveedorService.respaldar_pago`, mismo valor, motivo obligatorio).
    historico_sin_respaldo = models.BooleanField(default=False, db_index=True)
    respaldo_transaccion_uuid = models.UUIDField(null=True, blank=True, db_index=True)
    respaldo_motivo = models.CharField(max_length=300, blank=True, default="")

    # Entrega 4: el comprobante del correo (`bancos.SoportePagoCorreo`, sentido SALIDA) que origino el pago.
    soporte_correo_uuid = models.UUIDField(null=True, blank=True, db_index=True)

    class Meta:
        verbose_name = "Pago a proveedor"
        verbose_name_plural = "Pagos a proveedores"
        ordering = ["-fecha", "-id"]
        indexes = [models.Index(fields=["contabilizar", "fecha"])]

    def __str__(self):
        return f"Pago {self.monto} a {self.cuenta_pagar.numero_factura} ({self.fecha})"


class SoportePagoProveedor(BaseModel):
    """
    Evidencia de un pago a proveedor aplicado desde un comprobante hallado en el correo (Entrega 4 de CxP;
    simetrica de `clientes.SoportePagoCartera`).

    Se crea SOLO cuando una persona confirma el comprobante: congela los datos EXTRAIDOS del correo (remitente,
    recepcion, asunto, huella, lo leido del comprobante) por separado de los CONFIRMADOS (fecha efectiva,
    valor, medio, quien confirmo). Un correo candidato no es un pago. Una fila por pago (`grupo`).
    """

    FECHA_ORIGEN = [
        ("COMPROBANTE", "Fecha leida del comprobante"),
        ("CORREO", "Fecha de recepcion del correo (el comprobante no trae fecha)"),
        ("USUARIO", "Fecha indicada por quien confirmo"),
    ]
    ADJUNTO_ESTADO = [
        ("GUARDADO", "Adjunto original guardado"),
        ("SIN_ADJUNTO", "El correo no trae adjunto (soporte en el cuerpo)"),
        ("NO_DISPONIBLE", "No se pudo recuperar el adjunto del buzon"),
    ]

    uuid = models.UUIDField(default=uuid.uuid4, editable=False, unique=True, db_index=True)
    grupo = models.UUIDField(unique=True, help_text="PagoProveedor.grupo del pago que respalda.")
    soporte_correo_uuid = models.UUIDField(db_index=True)

    # Datos extraidos del correo y del comprobante (congelados al confirmar).
    remitente = models.CharField(max_length=255, blank=True, default="")
    asunto = models.CharField(max_length=500, blank=True, default="")
    recibido_en = models.DateTimeField(null=True, blank=True)
    buzon_uuid = models.UUIDField(null=True, blank=True)
    message_uid = models.BigIntegerField(null=True, blank=True)
    message_id_header = models.CharField(max_length=255, blank=True, default="")
    nombre_adjunto = models.CharField(max_length=255, blank=True, default="")
    sha256 = models.CharField(max_length=64)
    banco_detectado = models.CharField(max_length=30, blank=True, default="")
    monto_detectado = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True)
    fecha_detectada = models.DateField(null=True, blank=True)
    referencia_detectada = models.CharField(max_length=40, blank=True, default="")
    beneficiario_detectado = models.CharField(max_length=120, blank=True, default="")

    # Datos confirmados por el usuario.
    fecha_efectiva = models.DateField()
    fecha_efectiva_origen = models.CharField(max_length=12, choices=FECHA_ORIGEN)
    valor_pagado = models.DecimalField(max_digits=18, decimal_places=2)
    medio = models.CharField(max_length=15, blank=True, default="")
    referencia = models.CharField(max_length=60, blank=True, default="")
    observaciones = models.CharField(max_length=300, blank=True, default="")
    confirmado_por = models.ForeignKey(
        "perfil.Perfil",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="soportes_cxp_confirmados",
    )
    confirmado_at = models.DateTimeField()

    adjunto_original = models.FileField(
        upload_to="cxp/soportes/%Y/%m/",
        storage=_cxp_soportes_storage,
        null=True,
        blank=True,
    )
    adjunto_estado = models.CharField(
        max_length=14, choices=ADJUNTO_ESTADO, default="NO_DISPONIBLE"
    )

    class Meta:
        verbose_name = "Soporte de pago a proveedor"
        verbose_name_plural = "Soportes de pago a proveedores"
        ordering = ["-confirmado_at"]

    def __str__(self):
        return f"Soporte {self.sha256[:8]} ({self.fecha_efectiva})"


class Representante(BaseModel):
    """
    Representante legal o encargado autorizado de un Proveedor.

    SSoT: apps.proveedores (Proveedor FK)
    Patrón: 1 Proveedor → N Representantes (pero normalmente 1 es principal)
    """

    TIPO_DOCUMENTO = [
        ("CC", "Cédula de ciudadanía"),
        ("CE", "Cédula de extranjería"),
        ("PA", "Pasaporte"),
        ("NIT", "NIT"),
    ]

    # --- UUID Lookup Field (AGENTS.md SS14) ---
    uuid = models.UUIDField(
        default=uuid.uuid4,
        unique=True,
        db_index=True,
        editable=False,
    )

    # --- SSoT: Proveedor (parent) ---
    proveedor = models.ForeignKey(
        Proveedor,
        on_delete=models.CASCADE,
        related_name="representantes",
        db_index=True,
        help_text="Proveedor al que representa",
    )

    # --- Identificacion ---
    tipo_documento = models.CharField(
        max_length=5,
        choices=TIPO_DOCUMENTO,
        default="CC",
        help_text="Tipo de documento de identificacion",
    )
    numero_documento = models.CharField(
        max_length=32,
        help_text="Numero de documento (sin digito verificador)",
    )
    nombre_completo = models.CharField(
        max_length=255,
        help_text="Nombre completo de la persona",
    )

    # --- Contacto ---
    email_contacto = models.EmailField(
        blank=True,
        help_text="Email de contacto directo",
    )
    telefono_contacto = models.CharField(
        max_length=50,
        blank=True,
        help_text="Numero de telefono de contacto",
    )

    # --- Organizacional ---
    cargo = models.CharField(
        max_length=100,
        default="Representante Legal",
        help_text="Titulo o rol en la organizacion",
    )
    es_principal = models.BooleanField(
        default=True,
        help_text="Si es True, es el representante principal para correspondencia oficial",
    )

    class Meta:
        verbose_name = "Representante"
        verbose_name_plural = "Representantes"
        ordering = ["-es_principal", "nombre_completo"]
        constraints = [
            models.UniqueConstraint(
                fields=["proveedor", "numero_documento"],
                name="uniq_representante_proveedor_doc",
            )
        ]
        indexes = [
            models.Index(fields=["es_principal"]),
            models.Index(fields=["numero_documento"]),
            models.Index(fields=["email_contacto"]),
        ]

    def __str__(self):
        return f"{self.nombre_completo} ({self.numero_documento}) — {self.proveedor.razon_social}"


class ProveedorImportBatch(BaseModel):
    """
    Expediente de UNA importacion de proveedores desde Excel/CSV (alta masiva).

    PLAN_IMPORTAR_EXPORTAR_PROVEEDORES_EXCEL_CSV_LOOP.md (LOOP 1) -- mismo
    patron Batch+Row que `EmpleadoImportBatch`/`EmpleadoImportRow`
    (apps/empleados/models.py). Alcance confirmado: solo alta del
    registro base Proveedor, sin Representante (exigir_representante=False,
    mismo criterio ya sancionado para creacion automatizada).
    """

    class Status(models.TextChoices):
        PREVIEW = "PREVIEW", "Previsualizado"
        VALIDATING = "VALIDATING", "Validando"
        READY = "READY", "Listo para importar"
        PROCESSING = "PROCESSING", "Procesando"
        COMPLETED = "COMPLETED", "Completado"
        PARTIAL = "PARTIAL", "Completado con errores"
        FAILED = "FAILED", "Fallido"
        CANCELED = "CANCELED", "Cancelado"

    uuid = models.UUIDField(
        default=uuid.uuid4,
        editable=False,
        unique=True,
        db_index=True,
        help_text="Identificador unico universal (usado en API URLs)",
    )

    filename = models.CharField(max_length=255, verbose_name="Nombre de archivo")
    format = models.CharField(max_length=10, help_text="csv|xls|xlsx")
    sha256 = models.CharField(
        max_length=64,
        db_index=True,
        help_text="Hash del archivo original, usado para idempotencia (igual que empleados/facturas).",
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PREVIEW)

    rows_total = models.PositiveIntegerField(default=0)
    rows_valid = models.PositiveIntegerField(default=0)
    rows_invalid = models.PositiveIntegerField(default=0)
    rows_created = models.PositiveIntegerField(default=0, verbose_name="Proveedores creados")
    rows_duplicate = models.PositiveIntegerField(default=0)

    created_by = models.ForeignKey(
        "perfil.Perfil",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="lotes_importacion_proveedores",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        verbose_name = "Lote de Importación de Proveedores"
        verbose_name_plural = "Lotes de Importación de Proveedores"
        db_table = "proveedores_import_batch"
        indexes = [
            models.Index(fields=["status"], name="prov_imp_batch_status"),
        ]
        constraints = [
            models.UniqueConstraint(fields=["sha256"], name="prov_imp_batch_unique_sha"),
        ]

    def __str__(self):
        return f"ProveedorImportBatch({self.filename}, {self.status}, {self.rows_total} filas)"


class ProveedorImportRow(BaseModel):
    """Una fila normalizada dentro de un ProveedorImportBatch."""

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pendiente"
        VALID = "VALID", "Válida"
        INVALID = "INVALID", "Inválida"
        DUPLICATE_ROW = "DUPLICATE_ROW", "Documento ya existe"
        CREATED = "CREATED", "Proveedor creado"
        FAILED = "FAILED", "Error al procesar"

    uuid = models.UUIDField(default=uuid.uuid4, editable=False, unique=True, db_index=True)
    batch = models.ForeignKey(ProveedorImportBatch, on_delete=models.CASCADE, related_name="rows")
    row_number = models.PositiveIntegerField()

    raw_data = models.JSONField(help_text="Fila tal cual vino del archivo original.")
    normalized_data = models.JSONField(default=dict, blank=True)

    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    matched_proveedor = models.ForeignKey(
        Proveedor,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="filas_importacion",
        help_text="Solo se llena cuando status=CREATED.",
    )
    error_code = models.CharField(max_length=50, blank=True, default="")
    error_message = models.TextField(blank=True, default="")

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Fila de Importación de Proveedores"
        verbose_name_plural = "Filas de Importación de Proveedores"
        db_table = "proveedores_import_row"
        indexes = [
            models.Index(fields=["batch", "row_number"], name="prov_imp_row_batch_rownum"),
            models.Index(fields=["batch", "status"], name="prov_imp_row_batch_status"),
        ]
        ordering = ["batch", "row_number"]

    def __str__(self):
        return f"ProveedorImportRow(batch={self.batch_id}, row={self.row_number}, status={self.status})"


class SolicitudPagoProveedor(BaseModel):
    """
    Pago a proveedor registrado por un OPERADOR que espera la aprobacion de un ADMIN (D-P2, decision del usuario
    2026-11-13: "Operador registra, Admin aprueba").

    Mientras esta PENDIENTE no existe ningun `PagoProveedor`: no baja el saldo ni genera asiento. Guarda lo que
    el OPERADOR pidio (`datos`); al aprobar el Centro de Aprobaciones (otro ADMIN, nunca quien lo registro) se
    aplica con `PagoProveedorService.registrar_pago` / `CxpMailService.confirmar` y queda `APLICADA`.
    """

    ESTADOS = [
        ("PENDIENTE", "Pendiente de aprobacion"),
        ("APLICADA", "Aprobada y aplicada"),
        ("DEVUELTA", "Devuelta para correccion"),
        ("CANCELADA", "Cancelada"),
    ]

    uuid = models.UUIDField(default=uuid.uuid4, editable=False, unique=True, db_index=True)
    proveedor = models.ForeignKey(
        Proveedor, on_delete=models.PROTECT, related_name="solicitudes_pago"
    )
    estado = models.CharField(max_length=10, choices=ESTADOS, default="PENDIENTE", db_index=True)
    total = models.DecimalField(max_digits=15, decimal_places=2)
    datos = models.JSONField(
        default=dict,
        help_text="aplicaciones, fecha, medio, referencia, observaciones, valor_total_pago, transaccion_uuid, soporte_uuid.",
    )
    soporte_correo_uuid = models.UUIDField(
        null=True,
        blank=True,
        db_index=True,
        help_text="Comprobante del correo que reserva (si lo hay).",
    )
    solicitante = models.ForeignKey(
        "perfil.Perfil", on_delete=models.PROTECT, related_name="solicitudes_pago_proveedor"
    )
    resuelto_por = models.ForeignKey(
        "perfil.Perfil",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    resuelto_at = models.DateTimeField(null=True, blank=True)
    motivo = models.CharField(max_length=300, blank=True, default="")
    grupo_resultante = models.UUIDField(
        null=True, blank=True, help_text="PagoProveedor.grupo creado al aprobar."
    )

    class Meta:
        verbose_name = "Solicitud de pago a proveedor"
        verbose_name_plural = "Solicitudes de pago a proveedor"
        ordering = ["-created_at"]

    def __str__(self):
        return f"Solicitud de pago {self.total} a {self.proveedor_id} ({self.estado})"


class FondoCajaMenor(BaseModel):
    """
    Fondo de Caja Menor de un mes (D-P7, decisiones del usuario 2026-11-13).

    El monto lo fija la empresa al abrir el fondo (nunca un valor por defecto en codigo). El saldo no utilizado se
    TRASLADA al mes siguiente: `saldo_inicial` es el efectivo contado en el arqueo del mes anterior y la entrega
    de efectivo del mes es `monto_asignado - saldo_inicial`. Disponible = monto_asignado + reposiciones -
    egresos aprobados. Lo registra el OPERADOR (custodio) y lo aprueba/arquea un ADMIN.
    """

    ESTADOS = [("ABIERTO", "Abierto"), ("CERRADO", "Cerrado (arqueado)")]

    uuid = models.UUIDField(default=uuid.uuid4, editable=False, unique=True, db_index=True)
    periodo = models.DateField(unique=True, help_text="Primer dia del mes del fondo.")
    monto_asignado = models.DecimalField(max_digits=15, decimal_places=2)
    saldo_inicial = models.DecimalField(
        max_digits=15, decimal_places=2, default=0, help_text="Efectivo trasladado del arqueo del mes anterior."
    )
    tope_egreso = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Valor maximo de un egreso; vacio = sin tope (solo limita el saldo).",
    )
    custodio = models.ForeignKey("perfil.Perfil", on_delete=models.PROTECT, related_name="+")
    estado = models.CharField(max_length=10, choices=ESTADOS, default="ABIERTO", db_index=True)
    creado_por = models.ForeignKey("perfil.Perfil", on_delete=models.PROTECT, related_name="+")
    # arqueo de cierre
    efectivo_contado = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True)
    diferencia = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True)
    explicacion_diferencia = models.CharField(max_length=300, blank=True, default="")
    cerrado_por = models.ForeignKey(
        "perfil.Perfil", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    cerrado_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Fondo de Caja Menor"
        verbose_name_plural = "Fondos de Caja Menor"
        ordering = ["-periodo"]
        constraints = [
            models.CheckConstraint(condition=models.Q(monto_asignado__gt=0), name="cajamenor_monto_positivo"),
        ]

    def __str__(self):
        return f"Caja Menor {self.periodo:%Y-%m} ({self.estado})"


class EgresoCajaMenor(BaseModel):
    """Salida de efectivo del fondo, con soporte. Nace PENDIENTE (OPERADOR) o APROBADO (ADMIN)."""

    ESTADOS = [
        ("PENDIENTE", "Pendiente de aprobacion"),
        ("APROBADO", "Aprobado"),
        ("RECHAZADO", "Rechazado"),
        ("ANULADO", "Anulado"),
    ]
    SOPORTES = [
        ("FACTURA", "Factura"),
        ("DOCUMENTO_EQUIVALENTE", "Documento equivalente"),
        ("RECIBO", "Recibo o cuenta de cobro"),
        ("OTRO", "Otro soporte"),
    ]

    uuid = models.UUIDField(default=uuid.uuid4, editable=False, unique=True, db_index=True)
    fondo = models.ForeignKey(FondoCajaMenor, on_delete=models.PROTECT, related_name="egresos")
    fecha = models.DateField()
    valor = models.DecimalField(max_digits=15, decimal_places=2)
    beneficiario = models.CharField(max_length=200)
    concepto = models.CharField(max_length=300)
    categoria = models.CharField(max_length=60, blank=True, default="")
    soporte_tipo = models.CharField(max_length=25, choices=SOPORTES)
    soporte_referencia = models.CharField(max_length=80)
    cuenta_pagar = models.ForeignKey(
        CuentasPagar,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="egresos_caja_menor",
        help_text="Obligacion que se paga con este egreso (el pago queda en su historial, origen CAJA_MENOR).",
    )
    pago = models.OneToOneField(
        PagoProveedor, on_delete=models.PROTECT, null=True, blank=True, related_name="egreso_caja_menor"
    )
    estado = models.CharField(max_length=10, choices=ESTADOS, default="PENDIENTE", db_index=True)
    registrado_por = models.ForeignKey("perfil.Perfil", on_delete=models.PROTECT, related_name="+")
    resuelto_por = models.ForeignKey(
        "perfil.Perfil", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    resuelto_at = models.DateTimeField(null=True, blank=True)
    motivo = models.CharField(max_length=300, blank=True, default="")

    class Meta:
        verbose_name = "Egreso de Caja Menor"
        verbose_name_plural = "Egresos de Caja Menor"
        ordering = ["-fecha", "-created_at"]
        constraints = [
            models.CheckConstraint(condition=models.Q(valor__gt=0), name="cajamenor_egreso_positivo"),
        ]

    def __str__(self):
        return f"Egreso {self.valor} a {self.beneficiario} ({self.estado})"


class ReposicionCajaMenor(BaseModel):
    """Efectivo que un ADMIN entrega para restituir egresos YA aprobados (nunca se repone por rutina)."""

    uuid = models.UUIDField(default=uuid.uuid4, editable=False, unique=True, db_index=True)
    fondo = models.ForeignKey(FondoCajaMenor, on_delete=models.PROTECT, related_name="reposiciones")
    fecha = models.DateField()
    valor = models.DecimalField(max_digits=15, decimal_places=2)
    nota = models.CharField(max_length=300, blank=True, default="")
    registrado_por = models.ForeignKey("perfil.Perfil", on_delete=models.PROTECT, related_name="+")

    class Meta:
        verbose_name = "Reposicion de Caja Menor"
        verbose_name_plural = "Reposiciones de Caja Menor"
        ordering = ["-fecha", "-created_at"]
        constraints = [
            models.CheckConstraint(condition=models.Q(valor__gt=0), name="cajamenor_reposicion_positiva"),
        ]
