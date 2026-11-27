import uuid

from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.db import models

from apps.clientes.choices.ambito_plantilla import AMBITOS_PLANTILLA_CLIENTE
from apps.core.models import BaseModel

# Adjuntos de soportes de pago: privados (fuera de MEDIA_ROOT, que nginx sirve sin autenticacion);
# solo se entregan por un endpoint autenticado.
cartera_soportes_storage = FileSystemStorage(location=str(settings.PRIVATE_MEDIA_ROOT))


def _cartera_soportes_storage() -> FileSystemStorage:
    """Callable para el FileField: la migracion guarda esta referencia y no la ruta absoluta."""
    return cartera_soportes_storage


class PlantillaCliente(BaseModel):
    """
    Plantilla de gobernanza de un tipo de persona (NATURAL / JURIDICA): que datos debe traer el
    cliente, que documentos y regimenes admite y que retenciones puede declarar. Sus `parametros`
    (JSON, ver services/plantilla_parametros.py) se editan desde la UI sin tocar codigo.

    Una plantilla activa por ambito (GENERAL, NATURAL o JURIDICA). Duplicar crea una version nueva;
    cada cliente guarda una copia (`Cliente.plantilla_snapshot`), asi editarla no altera el historico.
    """

    uuid = models.UUIDField(default=uuid.uuid4, unique=True, db_index=True, editable=False)
    nombre = models.CharField(max_length=120)
    version = models.PositiveIntegerField(default=1)
    descripcion = models.TextField(blank=True, default="")
    ambito = models.CharField(max_length=10, choices=AMBITOS_PLANTILLA_CLIENTE, default="GENERAL")
    parametros = models.JSONField(default=dict)
    activa = models.BooleanField(default=False, db_index=True)
    vigente_desde = models.DateField(null=True, blank=True)

    class Meta:
        verbose_name = "Plantilla de cliente"
        verbose_name_plural = "Plantillas de cliente"
        ordering = ["-activa", "nombre", "-version"]
        constraints = [
            models.UniqueConstraint(
                fields=["nombre", "version"], name="uniq_plantilla_cliente_nombre_version"
            ),
            models.UniqueConstraint(
                fields=["ambito"],
                condition=models.Q(activa=True),
                name="uniq_plantilla_cliente_activa_por_ambito",
            ),
        ]

    def __str__(self):
        return f"{self.nombre} v{self.version}"


class Cliente(BaseModel):
    """Legal and commercial customer record."""

    TIPO_PERSONA = [
        ("NATURAL", "Persona natural"),
        ("JURIDICA", "Persona jurídica"),
    ]
    TIPO_DOCUMENTO = [
        ("CC", "Cédula de ciudadanía"),
        ("CE", "Cédula de extranjería"),
        ("NIT", "NIT"),
        ("PA", "Pasaporte"),
    ]
    REGIMEN = [
        ("SIMPLE", "Régimen Simple"),
        ("ORDINARIO", "Régimen Ordinario"),
        ("NO_RESP", "No responsable de IVA"),
    ]

    # UUID Lookup Field (AGENTS.md §14)
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, db_index=True, editable=False)

    tipo_persona = models.CharField(max_length=10, choices=TIPO_PERSONA)
    tipo_documento = models.CharField(max_length=5, choices=TIPO_DOCUMENTO)
    numero_documento = models.CharField(max_length=32)
    razon_social = models.CharField(max_length=180)
    nombre_comercial = models.CharField(max_length=180, blank=True)
    regimen_tributario = models.CharField(max_length=15, choices=REGIMEN)

    # Retenciones (NUEVO v3.5.0)
    es_retenedor = models.BooleanField(default=False, verbose_name="Es Agente Retenedor")
    aplica_retefuente = models.BooleanField(
        default=False, verbose_name="Aplica Retención en la Fuente"
    )
    retefuente_porcentaje = models.DecimalField(
        max_digits=5, decimal_places=2, default=0, verbose_name="Porcentaje Retefuente"
    )
    aplica_reteica = models.BooleanField(default=False, verbose_name="Aplica Retención de ICA")
    reteica_porcentaje = models.DecimalField(
        max_digits=5, decimal_places=3, default=0, verbose_name="Porcentaje ReteICA"
    )
    aplica_reteiva = models.BooleanField(default=False, verbose_name="Aplica Retención de IVA")
    reteiva_porcentaje = models.DecimalField(
        max_digits=5, decimal_places=2, default=0, verbose_name="Porcentaje ReteIVA"
    )
    email = models.EmailField(blank=True)
    telefono = models.CharField(max_length=32, blank=True)
    direccion = models.CharField(max_length=255, blank=True)
    ciudad = models.CharField(max_length=80, blank=True)
    # Datos que trae el RUT (DIAN) y que el formulario captura igual que el de proveedores.
    digito_verificacion = models.CharField(max_length=1, blank=True, help_text="DV del NIT")
    departamento = models.CharField(max_length=100, blank=True)
    codigo_postal = models.CharField(max_length=10, blank=True)
    telefono_alterno = models.CharField(max_length=32, blank=True, help_text="Segundo telefono")
    ciiu_secundario = models.CharField(
        max_length=4, blank=True, help_text="Actividad secundaria (CIIU)"
    )
    otras_actividades_ciiu = models.CharField(
        max_length=64, blank=True, help_text="Otras actividades (CIIU separados por coma)"
    )
    responsable_iva = models.BooleanField(default=False, help_text="Responsabilidad 48 del RUT")
    gran_contribuyente = models.BooleanField(default=False, help_text="Responsabilidad 13 del RUT")
    autoretenedor = models.BooleanField(default=False, help_text="Responsabilidad 15 del RUT")
    activo = models.BooleanField(default=True)
    observaciones = models.TextField(blank=True, help_text="Observaciones adicionales")
    # Plazo de pago pactado, en dias calendario desde la emision (por defecto 30). Es solo para el
    # control y el cobro de Cartera: la fecha de vencimiento de la propia factura manda y este plazo
    # solo la reemplaza cuando la factura no trae una. None = sin plazo (no se infiere vencimiento).
    dias_credito = models.PositiveSmallIntegerField(
        default=30,
        null=True,
        blank=True,
        verbose_name="Plazo de pago (dias)",
        help_text="Dias calendario de plazo desde la emision de la factura (0 = de contado)",
    )

    # Datos del RUT (DIAN) leidos con el servicio RUT Digest (PLAN_RUT_DIGEST.md): el resultado
    # normalizado completo (CIIU, responsabilidades, representantes...), no una columna por casilla.
    datos_rut = models.JSONField(
        null=True, blank=True, help_text="Resultado normalizado del RUT (esquema 1.0)"
    )
    ciiu_principal = models.CharField(
        max_length=4, blank=True, db_index=True, help_text="Actividad economica principal (CIIU)"
    )
    rut_verificado_en = models.DateTimeField(
        null=True, blank=True, help_text="Cuando se cargo el RUT"
    )

    # Gobernanza: plantilla con la que se registro el cliente y copia congelada de sus reglas
    # (editar la plantilla no cambia lo ya creado). Nullable solo por los clientes historicos.
    plantilla = models.ForeignKey(
        "clientes.PlantillaCliente",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="clientes",
        verbose_name="Plantilla de gobernanza",
    )
    plantilla_snapshot = models.JSONField(null=True, blank=True, editable=False)

    class Meta:
        verbose_name = "Cliente"
        verbose_name_plural = "Clientes"
        ordering = ["razon_social"]
        constraints = [
            models.UniqueConstraint(
                fields=["tipo_documento", "numero_documento"],
                name="uniq_doc_cliente",
            )
        ]
        indexes = [
            models.Index(fields=["activo"]),
            models.Index(fields=["numero_documento"]),
        ]

    def __str__(self):
        return f"{self.razon_social} ({self.numero_documento})"

    @property
    def contacto_comercial(self):
        """Contacto comercial activo: a quien van las cotizaciones y quien figura en las facturas.
        Nunca se cae al correo de facturacion (`email`) del cliente."""
        return self.contactos.filter(es_contacto_comercial=True, activo=True).first()


class ClienteCuentaBancaria(BaseModel):
    """PLAN_REESTRUCTURACION_CAUSACIONES_BANCOS_CONCILIACION_CXC_CXP_UI_LOOP.md
    (LOOP 7, BAN-P1-01, 2026-10-07): gap real -- Cliente no tenia ningun
    maestro de cuentas bancarias, a diferencia de Proveedor (que ya tiene
    banco/tipo_cuenta/numero_cuenta como campos planos, suficiente para V1
    segun el plan). Un cliente puede tener varias cuentas (empresas grandes
    pagan desde distintas cuentas segun la sede/departamento que origina el
    pago); por eso aqui si se modela como tabla aparte en vez de campos
    planos en Cliente.

    `numero_cuenta_normalizado` (solo digitos, sin espacios/guiones) es la
    clave real de matching en Bancos -- nunca se compara `numero_cuenta` tal
    cual, porque el mismo numero puede llegar formateado distinto segun el
    extracto de origen (con guiones, espacios, etc)."""

    TIPO_CUENTA_BANCARIA = [
        ("AHORROS", "Ahorros"),
        ("CORRIENTE", "Corriente"),
    ]

    uuid = models.UUIDField(default=uuid.uuid4, unique=True, db_index=True, editable=False)
    cliente = models.ForeignKey(
        Cliente,
        on_delete=models.CASCADE,
        related_name="cuentas_bancarias",
        db_index=True,
    )
    banco = models.CharField(max_length=100)
    tipo_cuenta = models.CharField(max_length=20, choices=TIPO_CUENTA_BANCARIA)
    numero_cuenta = models.CharField(max_length=50, help_text="Tal como el cliente la reporta")
    numero_cuenta_normalizado = models.CharField(
        max_length=50,
        db_index=True,
        editable=False,
        help_text="Solo digitos -- clave real de matching, nunca se edita a mano",
    )
    titular = models.CharField(
        max_length=180,
        blank=True,
        help_text="Si la cuenta esta a nombre de alguien distinto al cliente (ej. representante)",
    )
    activo = models.BooleanField(default=True)
    observaciones = models.TextField(blank=True)

    class Meta:
        verbose_name = "Cuenta Bancaria de Cliente"
        verbose_name_plural = "Cuentas Bancarias de Clientes"
        ordering = ["cliente", "-activo"]
        constraints = [
            models.UniqueConstraint(
                fields=["numero_cuenta_normalizado"],
                name="uniq_cuenta_bancaria_cliente",
            )
        ]
        indexes = [
            models.Index(fields=["activo"]),
        ]

    def save(self, *args, **kwargs):
        import re

        self.numero_cuenta_normalizado = re.sub(r"\D", "", self.numero_cuenta or "")
        super().save(*args, **kwargs)

    def __str__(self):
        return (
            f"{self.banco} ****{self.numero_cuenta_normalizado[-4:]} ({self.cliente.razon_social})"
        )


class ContactoCliente(BaseModel):
    """Contact record attached to a customer."""

    # UUID Lookup Field (AGENTS.md §14)
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, db_index=True, editable=False)

    cliente = models.ForeignKey(
        Cliente,
        on_delete=models.CASCADE,
        related_name="contactos",
        help_text="Cliente propietario del contacto",
    )
    nombre_completo = models.CharField(max_length=180, help_text="Nombre del contacto")
    cargo = models.CharField(max_length=100, blank=True, help_text="Cargo del contacto")
    email = models.EmailField(help_text="Correo del contacto")
    telefono = models.CharField(max_length=32, blank=True, help_text="Telefono del contacto")
    activo = models.BooleanField(default=True, help_text="Estado del contacto")
    is_principal = models.BooleanField(default=False, help_text="Marca el contacto principal")
    # mision "Clientes + Cartera" (2026-09-11) seccion 7-10: un Cliente
    # JURIDICA exige un representante legal (persona natural) asociado.
    # Se modela como rol sobre ContactoCliente (Caso B del mission brief)
    # en vez de una entidad PersonaNatural/RepresentanteLegal nueva -- no
    # hay evidencia de otros usos de "persona natural" en el dominio que
    # justifiquen una entidad separada, y este campo no duplica datos ya
    # capturados por ContactoCliente (nombre/documento vive ahi mismo).
    es_representante_legal = models.BooleanField(
        default=False,
        help_text="Marca a este contacto como el representante legal del cliente (requerido si Cliente.tipo_persona=JURIDICA)",
    )

    # Persona con la que se trata lo comercial (cotizaciones, creacion de facturas). NO es el correo
    # de facturacion del cliente (`Cliente.email`): a las cotizaciones se escribe a este contacto.
    es_contacto_comercial = models.BooleanField(
        default=False,
        help_text="Contacto comercial: destinatario de cotizaciones y contacto de las facturas",
    )

    class Meta:
        verbose_name = "Contacto de Cliente"
        verbose_name_plural = "Contactos de Clientes"
        ordering = ["-is_principal", "nombre_completo"]
        constraints = [
            models.UniqueConstraint(
                fields=["cliente", "email"],
                name="uniq_contacto_cliente_email",
            )
        ]
        indexes = [
            models.Index(fields=["cliente", "activo"]),
            models.Index(fields=["cliente", "is_principal"]),
        ]

    def __str__(self):
        return f"{self.nombre_completo} ({self.email})"


class Cartera(BaseModel):
    """
    Cartera (Cuentas por Cobrar) del Cliente.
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
    cliente = models.ForeignKey(
        Cliente,
        on_delete=models.CASCADE,
        related_name="carteras",
        db_index=True,
    )
    numero_factura = models.CharField(
        max_length=50,
        help_text="Numero de factura de venta",
    )
    factura_uuid = models.UUIDField(
        null=True,
        blank=True,
        db_index=True,
        help_text="UUID de la factura de venta (referencia blanda)",
    )
    fecha_emision = models.DateField(help_text="Fecha de emision de la factura")
    fecha_vencimiento = models.DateField(
        db_index=True, help_text="Fecha de vencimiento de la obligacion"
    )
    valor_total = models.DecimalField(
        max_digits=18, decimal_places=2, help_text="Monto total de la deuda"
    )
    valor_pagado = models.DecimalField(
        max_digits=18, decimal_places=2, default=0, help_text="Monto pagado"
    )
    # Retenciones que el cliente practico sobre la factura (ReteFuente, ReteICA, ReteIVA registradas en
    # contabilidad.Retencion sobre la Factura de venta). No son plata que vaya a entrar: el saldo por cobrar
    # es valor_total - valor_retenciones - valor_pagado. Se recalcula en save() desde la factura.
    valor_retenciones = models.DecimalField(
        max_digits=18,
        decimal_places=2,
        default=0,
        editable=False,
        help_text="Retenciones practicadas por el cliente sobre la factura",
    )
    saldo = models.DecimalField(
        max_digits=18, decimal_places=2, default=0, editable=False, help_text="Saldo pendiente"
    )
    estado_pago = models.CharField(
        max_length=15,
        choices=ESTADO_PAGO,
        default="SIN_PAGO",
        db_index=True,
    )
    observaciones = models.TextField(blank=True)

    class Meta:
        verbose_name = "Cartera"
        verbose_name_plural = "Carteras"
        ordering = ["fecha_vencimiento", "numero_factura"]
        constraints = [
            models.UniqueConstraint(
                fields=["cliente", "numero_factura"],
                name="uniq_cartera_factura_cliente",
            )
        ]
        indexes = [
            models.Index(fields=["estado_pago"]),
            models.Index(fields=["cliente", "estado_pago"]),
            models.Index(fields=["numero_factura"]),
            models.Index(fields=["fecha_vencimiento"]),
            models.Index(fields=["factura_uuid"]),
        ]

    def __str__(self):
        return f"Factura {self.numero_factura} - {self.cliente.razon_social} - {self.estado_pago}"

    def retenciones_de_la_factura(self):
        """Suma de las retenciones vigentes (no reversadas) registradas sobre la Factura de venta."""
        from decimal import Decimal

        if not self.factura_uuid:
            return Decimal("0")
        from apps.contabilidad.models import Retencion
        from apps.facturas.models import Factura

        factura_id = (
            Factura.objects.filter(uuid=self.factura_uuid).values_list("id", flat=True).first()
        )
        if factura_id is None:
            return Decimal("0")
        total = Retencion.objects.filter(
            documento_origen_app="facturas",
            documento_origen_modelo="Factura",
            documento_origen_id=factura_id,
            reversada=False,
        ).aggregate(t=models.Sum("monto"))["t"]
        return total or Decimal("0")

    def save(self, *args, **kwargs):
        from decimal import Decimal

        if self.valor_pagado is None or self.valor_pagado < Decimal("0"):
            self.valor_pagado = Decimal("0")

        self.valor_retenciones = self.retenciones_de_la_factura()
        self.saldo = self.valor_total - self.valor_retenciones - self.valor_pagado
        update_fields = kwargs.get("update_fields")
        if update_fields is not None and "saldo" in update_fields:
            kwargs["update_fields"] = {*update_fields, "valor_retenciones"}

        if self.valor_pagado == Decimal("0"):
            self.estado_pago = "SIN_PAGO"
        elif self.saldo <= Decimal("0"):
            self.saldo = Decimal("0")
            self.estado_pago = "PAGADA"
        else:
            self.estado_pago = "PARCIAL"

        super().save(*args, **kwargs)


class CarteraNota(BaseModel):
    """
    Anotacion de seguimiento sobre una obligacion de Cartera (mision
    "Clientes + Cartera" seccion 29-30, 2026-09-11): historial append-only
    de interacciones ("cliente informa que paga viernes", "abono por
    consignacion", etc.) -- nunca sobrescribe/reemplaza `Cartera.
    observaciones` (que sigue existiendo, sin cambios, para el caso de uso
    simple de un solo texto libre). Cada nota conserva quien la escribio y
    cuando; no tiene update/delete en el Service Layer (misma semantica de
    inmutabilidad ya usada para `Devengo`/historial de estados en otras
    apps de este proyecto).
    """

    TIPO = [
        ("SEGUIMIENTO", "Seguimiento"),
        ("PROMESA_PAGO", "Promesa de pago"),
        ("DISPUTA", "Disputa/Reclamo"),
        ("OTRO", "Otro"),
    ]

    uuid = models.UUIDField(default=uuid.uuid4, unique=True, db_index=True, editable=False)
    cartera = models.ForeignKey(
        Cartera,
        on_delete=models.CASCADE,
        related_name="notas",
        db_index=True,
    )
    # FK a perfil.Perfil (nunca al modelo de usuario global)
    # -- SET_NULL: conserva la nota aunque el perfil que la escribio sea
    # eliminado despues.
    usuario = models.ForeignKey(
        "perfil.Perfil",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="cartera_notas",
    )
    tipo = models.CharField(max_length=20, choices=TIPO, default="SEGUIMIENTO")
    texto = models.TextField()

    class Meta:
        verbose_name = "Nota de Cartera"
        verbose_name_plural = "Notas de Cartera"
        ordering = ["-created_at"]

    def __str__(self):
        return f"Nota {self.get_tipo_display()} - {self.cartera.numero_factura}"


class PagoCliente(BaseModel):
    """
    Cada cobro (o reverso) aplicado a una factura de venta: el hecho que Contabilidad lee
    (Modelo Pull, ExtractorCobrosCliente) para cancelar la cuenta por cobrar contra el banco.

    `Cartera.valor_pagado` sigue siendo el acumulado; este registro es el detalle con fecha.
    Un reverso (p. ej. se desconcilia un ingreso del banco) es un registro con monto NEGATIVO.
    `contabilizar=False` deja el cobro sin asiento (p. ej. facturas que ya estaban cobradas antes
    de usar el ERP y cuya fecha real no se conoce): el contador decide si se contabiliza luego.
    Espejo de `proveedores.PagoProveedor` (G6-02).
    """

    ORIGENES = [
        ("MANUAL", "Cobro o abono registrado a mano"),
        ("BANCOS", "Conciliacion bancaria"),
        ("HISTORICO", "Cobro anterior al ERP (carga historica)"),
        ("CORREO", "Soporte de pago hallado en el correo"),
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
    cartera = models.ForeignKey(
        Cartera,
        on_delete=models.PROTECT,
        related_name="cobros",
        verbose_name="Cartera",
    )
    fecha = models.DateField(help_text="Fecha en que se cobro (la del asiento contable).")
    monto = models.DecimalField(
        max_digits=18,
        decimal_places=2,
        help_text="Valor cobrado; negativo si es un reverso.",
    )
    origen = models.CharField(max_length=10, choices=ORIGENES, default="MANUAL")
    observaciones = models.CharField(max_length=300, blank=True, default="")
    contabilizar = models.BooleanField(
        default=True,
        help_text="Si es False, este cobro no genera asiento contable.",
    )

    # Plan de Cartera (2026-11-11), Fase 1: cada fila es la APLICACION de un pago a una factura.
    # Un pago recibido que cubre varias facturas son varias filas con el mismo `grupo`.
    # Solo existe lo CONFIRMADO: un candidato (p. ej. un correo) no es un pago hasta que una
    # persona lo confirma.
    medio = models.CharField(max_length=15, choices=MEDIOS, blank=True, default="")
    referencia = models.CharField(max_length=60, blank=True, default="")
    estado = models.CharField(max_length=10, choices=ESTADOS, default="CONFIRMADO", db_index=True)
    grupo = models.UUIDField(
        null=True,
        blank=True,
        db_index=True,
        help_text="Agrupa las aplicaciones de un mismo pago recibido.",
    )
    # Puede diferir de la suma de `monto` del grupo: lo que supera el saldo (o los centavos que faltan) no
    # se abona (ver `business_service.valor_a_aplicar`).
    valor_recibido = models.DecimalField(
        max_digits=18,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Valor total del pago recibido (la suma de sus aplicaciones).",
    )
    soporte_correo_uuid = models.UUIDField(
        null=True,
        blank=True,
        db_index=True,
        help_text="bancos.SoportePagoCorreo que respalda el pago (referencia blanda).",
    )
    registrado_por = models.ForeignKey(
        "perfil.Perfil",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="cobros_registrados",
    )
    confirmado_por = models.ForeignKey(
        "perfil.Perfil",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="cobros_confirmados",
    )
    confirmado_at = models.DateTimeField(null=True, blank=True)
    reversa_de = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="reversos",
        help_text="Si esta fila es un reverso, el cobro que deshace.",
    )
    motivo_reverso = models.CharField(max_length=300, blank=True, default="")

    class Meta:
        verbose_name = "Cobro de cliente"
        verbose_name_plural = "Cobros de clientes"
        ordering = ["-fecha", "-id"]
        indexes = [models.Index(fields=["contabilizar", "fecha"])]

    def __str__(self):
        return f"Cobro {self.monto} de {self.cartera.numero_factura} ({self.fecha})"


class SoportePagoCartera(BaseModel):
    """
    Evidencia de un pago aplicado desde un soporte hallado en el correo (plan de Cartera, Fase 5).

    Se crea SOLO cuando una persona confirma el soporte: congela los datos EXTRAIDOS del correo
    (remitente, recepcion, asunto, huella, lo leido del comprobante) por separado de los datos
    CONFIRMADOS (fecha efectiva, valor, medio, quien confirmo). Un correo candidato no es un pago:
    sin confirmacion no existe esta fila. Una fila por pago (`grupo` de las aplicaciones).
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
    grupo = models.UUIDField(unique=True, help_text="PagoCliente.grupo del pago que respalda.")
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
    pagador_detectado = models.CharField(max_length=120, blank=True, default="")

    # Datos confirmados por el usuario.
    fecha_efectiva = models.DateField()
    fecha_efectiva_origen = models.CharField(max_length=12, choices=FECHA_ORIGEN)
    valor_recibido = models.DecimalField(max_digits=18, decimal_places=2)
    medio = models.CharField(max_length=15, blank=True, default="")
    referencia = models.CharField(max_length=60, blank=True, default="")
    observaciones = models.CharField(max_length=300, blank=True, default="")
    confirmado_por = models.ForeignKey(
        "perfil.Perfil",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="soportes_cartera_confirmados",
    )
    confirmado_at = models.DateTimeField()

    adjunto_original = models.FileField(
        upload_to="cartera/soportes/%Y/%m/",
        storage=_cartera_soportes_storage,
        null=True,
        blank=True,
    )
    adjunto_estado = models.CharField(
        max_length=14, choices=ADJUNTO_ESTADO, default="NO_DISPONIBLE"
    )

    class Meta:
        verbose_name = "Soporte de pago de Cartera"
        verbose_name_plural = "Soportes de pago de Cartera"
        ordering = ["-confirmado_at"]

    def __str__(self):
        return f"Soporte {self.sha256[:8]} ({self.fecha_efectiva})"
