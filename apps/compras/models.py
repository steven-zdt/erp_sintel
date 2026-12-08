import uuid as uuid_module
from decimal import Decimal

from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.core.validators import MinValueValidator
from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.core.models import BaseModel, SedeAwareModel

# Nunca bajo /media/ (nginx lo sirve sin autenticacion).
soportes_oc_storage = FileSystemStorage(location=str(settings.PRIVATE_MEDIA_ROOT))


def _soportes_oc_storage() -> FileSystemStorage:
    """Callable para el FileField (la migracion no guarda la ruta absoluta)."""
    return soportes_oc_storage


class PlantillaOrdenCompra(BaseModel):
    """
    Plantilla de numeracion documental. El nombre de la
    clase se conserva por compatibilidad (evita una migracion de rename que
    tocaria FKs en todo apps.compras) pero desde `tipo_documento` deja
    de ser exclusiva de Orden de Compra -- PLAN_NUEVA_REQUISICION_NUMERACION_
    CLIENTE_COTIZACIONES.md Fase A: una misma plantilla parametrizada por
    tipo, reutilizando el motor de asignacion existente (select_for_update +
    F('consecutivo_actual')+1), en vez de crear una tabla paralela para
    Requisicion.
    """

    class TipoDocumento(models.TextChoices):
        ORDEN_COMPRA = "ORDEN_COMPRA", _("Orden de Compra")
        REQUISICION = "REQUISICION", _("Requisición de Compra")

    uuid = models.UUIDField(default=uuid_module.uuid4, editable=False, unique=True, db_index=True)
    tipo_documento = models.CharField(
        max_length=20,
        choices=TipoDocumento.choices,
        default=TipoDocumento.ORDEN_COMPRA,
        db_index=True,
        verbose_name=_("Tipo de Documento"),
        help_text=_(
            "Documento que numera esta plantilla: Orden de Compra o Requisición de Compra."
        ),
    )
    nombre = models.CharField(max_length=100, verbose_name=_("Nombre de Plantilla"))
    prefijo = models.CharField(
        max_length=10,
        blank=True,
        verbose_name=_("Prefijo"),
        help_text=_("Ej: OC, COM. Dejar vacio si no aplica."),
    )
    rango_desde = models.IntegerField(
        validators=[MinValueValidator(1)], verbose_name=_("Rango Desde")
    )
    rango_hasta = models.IntegerField(
        validators=[MinValueValidator(1)], verbose_name=_("Rango Hasta")
    )
    consecutivo_actual = models.IntegerField(
        default=1,
        db_index=True,
        verbose_name=_("Consecutivo Actual"),
        help_text=_("Proximo numero a asignar. Se incrementa automaticamente."),
    )
    vigente = models.BooleanField(default=True, db_index=True, verbose_name=_("Vigente (Activa)"))

    # --- Gobernanza (regla de plantilla centralizada) -------------------------------------
    # La plantilla ya no solo numera: define el etiquetado completo y las reglas de calculo,
    # retenciones y limites que heredan la Requisicion y la Orden de Compra (ver
    # services/plantilla_parametros.py y services/gobernanza_service.py).
    descripcion = models.CharField(max_length=255, blank=True, default="")
    sufijo = models.CharField(
        max_length=10,
        blank=True,
        default="",
        verbose_name=_("Sufijo"),
        help_text=_("Se agrega al final del numero. Ej: -2026."),
    )
    relleno_ceros = models.PositiveSmallIntegerField(
        default=0,
        verbose_name=_("Digitos del consecutivo"),
        help_text=_("Rellena con ceros a la izquierda. 0 = sin relleno (OC-7); 5 = OC-00007."),
    )
    por_defecto = models.BooleanField(
        default=False,
        db_index=True,
        verbose_name=_("Por defecto"),
        help_text=_("Plantilla que se preselecciona al crear el documento de este tipo."),
    )
    parametros = models.JSONField(
        default=dict,
        blank=True,
        verbose_name=_("Reglas de gobernanza"),
        help_text=_("Calculo, retenciones y limites (ver services/plantilla_parametros.py)."),
    )

    @property
    def reglas_json(self) -> str:
        """Reglas completas (con los valores por defecto) para que el formulario las resuma."""
        import json

        from apps.compras.services.plantilla_parametros import ReglasCompra

        return json.dumps(ReglasCompra(self.parametros).datos)

    def formar_numero(self):
        """Retorna el numero completo: prefijo-consecutivo(con relleno)sufijo."""
        consecutivo = str(self.consecutivo_actual).zfill(self.relleno_ceros or 0)
        base = f"{self.prefijo}-{consecutivo}" if self.prefijo else consecutivo
        return f"{base}{self.sufijo}"

    def esta_en_rango(self):
        """Verifica que el consecutivo_actual no haya superado el rango_hasta."""
        return self.consecutivo_actual <= self.rango_hasta

    def clean(self):
        from django.core.exceptions import ValidationError

        if self.rango_desde and self.rango_hasta and self.rango_desde > self.rango_hasta:
            raise ValidationError(
                {"rango_hasta": _("El rango_hasta debe ser mayor o igual a rango_desde.")}
            )

    class Meta(BaseModel.Meta):
        verbose_name = _("Plantilla de Numeración")
        verbose_name_plural = _("Plantillas de Numeración")
        ordering = ["-vigente", "-created_at"]
        indexes = [
            models.Index(fields=["vigente"]),
            models.Index(fields=["tipo_documento", "vigente"]),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(rango_hasta__gte=models.F("rango_desde")),
                name="plantilla_oc_rango_hasta_gte_rango_desde",
            ),
            models.CheckConstraint(
                condition=models.Q(consecutivo_actual__gte=models.F("rango_desde")),
                name="plantilla_oc_consecutivo_gte_rango_desde",
            ),
            models.UniqueConstraint(
                fields=["tipo_documento"],
                condition=models.Q(por_defecto=True),
                name="uniq_plantilla_compras_por_defecto_por_tipo",
            ),
        ]

    def __str__(self):
        return (
            f"{self.prefijo or 'SIN-PREFIJO'} {self.rango_desde}-{self.rango_hasta} ({self.nombre})"
        )


class OrdenCompra(SedeAwareModel):
    """
    Orden de Compra.
    Gestiona la cabecera del documento transaccional de compras.

    Piloto del Contexto Organizacional (docs/ADR-003-contexto-organizacional-
    sede-area.md): hereda SedeAwareModel en vez de BaseModel, por
    lo que gana `sede` (Sede emisora de la orden, obligatoria para ordenes
    nuevas) y `area` (Area solicitante, opcional).
    """

    ESTADO_CHOICES = [
        ("BORRADOR", _("Borrador")),
        ("PENDIENTE", _("Pendiente por Aprobar")),
        ("APROBADA", _("Aprobada")),
        ("PARCIAL", _("Recepcion Parcial")),
        ("RECIBIDA", _("Recibida/Completada")),
        ("ANULADA", _("Anulada")),
    ]

    # Endurece SedeAwareModel.sede (nullable por defecto, pensada como punto
    # de partida para la migracion controlada de un futuro adoptante) a
    # obligatoria: la migracion 0006 (backfill) + 0007 (harden NOT NULL a
    # nivel de BD) de este app ya garantizan que toda fila tiene sede_id.
    sede = models.ForeignKey(
        "empresa.Sede",
        on_delete=models.PROTECT,
        related_name="%(app_label)s_%(class)s_related",
        verbose_name=_("Sede"),
        help_text=_(
            "Sede propietaria del registro (Contexto Organizacional). Obligatoria para nuevos registros."
        ),
        null=False,
        blank=False,
        db_index=True,
    )

    uuid = models.UUIDField(default=uuid_module.uuid4, unique=True, db_index=True, editable=False)

    plantilla = models.ForeignKey(
        PlantillaOrdenCompra,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="ordenes_compra",
        verbose_name=_("Plantilla de Orden de Compra"),
    )

    consecutivo = models.IntegerField(db_index=True, verbose_name=_("Consecutivo"))

    numero_documento = models.CharField(
        max_length=50, null=True, blank=True, db_index=True, verbose_name=_("Numero de Documento")
    )

    proveedor = models.ForeignKey(
        "proveedores.Proveedor",
        on_delete=models.PROTECT,
        related_name="ordenes_compra",
        verbose_name=_("Proveedor"),
    )

    proyecto = models.ForeignKey(
        "proyectos.Proyecto",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ordenes_compra",
        verbose_name=_("Proyecto"),
    )

    documento_soporte = models.ForeignKey(
        "gastos.DocumentoSoporte",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ordenes_compra",
        verbose_name=_("Documento Soporte / Gasto"),
    )

    # FACTURAS-UI-CRONO-01: vinculacion MANUAL (nunca automatica) de una
    # Factura de naturaleza COMPRA ya persistida en el modulo Facturas --
    # mismo patron 1:1 ya usado por Venta.factura_asociada
    # (apps/ventas/models.py), decision explicita del usuario ante
    # el hallazgo de que Compras no tenia NINGUN mecanismo de vinculo
    # (VCF-004, quedaba DEFERRED). NUNCA se crea una Factura desde aqui.
    factura_asociada = models.OneToOneField(
        "facturas.Factura",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="orden_compra_origen",
        verbose_name=_("Factura electronica DIAN"),
    )

    # REQUISICIONES: FASE A/B superadas (docs/compras/REQUISICIONES_DESIGN.md
    # #8-9) -- el FK unico + escape es_excepcional se reemplazaron por una
    # relacion N:N real (ver OrdenCompraRequisicion mas abajo), per
    # PLAN_CENTRO_APROBACIONES_DASHBOARD_COMPRAS.md #3: "No resolver esto con
    # un FK unico" y "La excepcion es_excepcional no debe seguir funcionando
    # para nuevas OC". 0 filas reales usaban este FK al momento del cambio
    # (verificado, tenant `admin`) -- sin backfill, sin datos ficticios.

    # Origen de la compra (decision del usuario 2026-12-08): toda orden NUEVA exige proyecto,
    # cotizacion o factura de venta, propio o de sus requisiciones.
    cotizacion = models.ForeignKey(
        "cotizaciones.Cotizacion",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ordenes_compra",
        verbose_name=_("Cotizacion de origen"),
    )
    factura_venta = models.ForeignKey(
        "facturas.Factura",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ordenes_compra_respaldo",
        verbose_name=_("Factura de venta de origen"),
    )

    # Cotizacion del proveedor y su costo real: SOLO para comparar (no cambian totales ni CxP).
    cotizacion_proveedor_pdf = models.FileField(
        upload_to="compras/cotizaciones_proveedor/%Y/",
        storage=_soportes_oc_storage,
        blank=True,
        verbose_name=_("Cotizacion del proveedor (PDF)"),
    )
    costo_real_proveedor = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.00"))],
        verbose_name=_("Costo real del proveedor"),
    )
    observacion_costo_proveedor = models.TextField(
        blank=True, default="", verbose_name=_("Observacion del costo del proveedor")
    )

    # Obligatoria cuando la orden supera su centro de costos (ControlCostosService).
    nota_sobrecosto = models.TextField(
        blank=True, default="", verbose_name=_("Nota del sobrecosto")
    )

    fecha = models.DateField(verbose_name=_("Fecha de Emision"))

    fecha_entrega = models.DateField(
        null=True, blank=True, verbose_name=_("Fecha de Entrega Pactada")
    )

    estado = models.CharField(
        max_length=20,
        choices=ESTADO_CHOICES,
        default="BORRADOR",
        db_index=True,
        verbose_name=_("Estado"),
    )

    subtotal = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
    )

    impuestos = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
    )

    total = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
    )

    # Gobernanza: descuento y retenciones se calculan con las reglas de la plantilla; el documento
    # guarda copia de esas reglas. total = subtotal - descuento + impuestos;
    # total_a_pagar = total - retenciones (es lo que nace como Cuenta por Pagar).
    descuento = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    retefuente = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    reteica = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    reteiva = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    total_a_pagar = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    plantilla_snapshot = models.JSONField(null=True, blank=True, editable=False)

    observaciones = models.TextField(blank=True, verbose_name=_("Observaciones"))

    class Meta(BaseModel.Meta):
        verbose_name = _("Orden de Compra")
        verbose_name_plural = _("Ordenes de Compra")
        ordering = ["-fecha", "-consecutivo"]
        indexes = [
            models.Index(fields=["fecha"]),
            models.Index(fields=["estado"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["numero_documento"], name="unique_orden_compra_numero_documento"
            ),
            models.CheckConstraint(
                condition=models.Q(fecha_entrega__isnull=True)
                | models.Q(fecha_entrega__gte=models.F("fecha")),
                name="orden_compra_fecha_entrega_gte_fecha",
            ),
        ]

    def __str__(self):
        if self.numero_documento:
            return f"{self.numero_documento} ({self.proveedor})"
        return f"OC-{self.consecutivo} ({self.proveedor})"

    @property
    def factura_diferencia(self):
        """
        PLAN_VINCULAR_FACTURA_COMPRA_COMPRAS Fase 32: la Factura vinculada
        puede diferir legitimamente del total de la Orden (fletes,
        descuentos, ajustes de ultima hora del proveedor) -- solo
        informativo, nunca bloquea ni corrige nada automaticamente.
        Retorna None si no hay Factura vinculada.
        """
        if not self.factura_asociada_id or self.factura_asociada.total is None:
            return None
        return self.factura_asociada.total - self.total


class ItemOrdenCompra(BaseModel):
    """
    Detalle de items de una Orden de Compra.
    """

    uuid = models.UUIDField(default=uuid_module.uuid4, unique=True, db_index=True, editable=False)

    orden_compra = models.ForeignKey(
        OrdenCompra,
        on_delete=models.CASCADE,
        related_name="items",
        verbose_name=_("Orden de Compra"),
    )

    descripcion = models.CharField(max_length=255, verbose_name=_("Descripcion"))

    item_inventario_uuid = models.UUIDField(
        null=True,
        blank=True,
        db_index=True,
        help_text=_("Soft reference a Producto o Servicio del catalogo de inventario"),
    )

    # Trazabilidad por linea (PLAN_CENTRO_APROBACIONES_DASHBOARD_COMPRAS.md
    # #4: "cada linea de OC debe poder identificar su origen"). Soft
    # reference sin FK, mismo patron que item_inventario_uuid arriba -- el
    # flujo crear_orden_desde_requisicion() ya recibia este UUID por linea
    # en su payload (items_ordenados[].requisicion_item_uuid), solo faltaba
    # persistirlo. NULL cuando la orden se crea con requisiciones pero sin
    # desglose por item (o para ordenes historicas).
    requisicion_item_uuid = models.UUIDField(
        null=True,
        blank=True,
        db_index=True,
        help_text=_("Soft reference al RequisicionCompraItem que origino esta linea, si aplica."),
    )

    cantidad = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
        verbose_name=_("Cantidad"),
    )

    valor_unitario = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.00"))],
        verbose_name=_("Valor Unitario"),
    )

    # Lo que cobra el proveedor por unidad (sin IVA). Solo compara: no cambia ningun total.
    costo_real_unitario = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.00"))],
        verbose_name=_("Costo real unitario del proveedor"),
    )

    porcentaje_iva = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
        verbose_name=_("Porcentaje IVA"),
    )

    valor_iva = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
        verbose_name=_("Valor IVA"),
    )

    subtotal = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.00"))],
        verbose_name=_("Subtotal"),
    )

    total = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.00"))],
        verbose_name=_("Total"),
    )

    cantidad_recibida = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
        verbose_name=_("Cantidad Recibida"),
        help_text=_(
            "Acumulado de recepciones CONFIRMADA para este item (F21). "
            "cantidad_recibida <= cantidad siempre; actualizado transaccionalmente "
            "por RecepcionCompraBusinessService bajo select_for_update, mismo "
            "patron que Producto.stock_actual en KardexService."
        ),
    )

    class Meta(BaseModel.Meta):
        verbose_name = _("Item Orden de Compra")
        verbose_name_plural = _("Items Orden de Compra")
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(cantidad_recibida__lte=models.F("cantidad")),
                name="item_orden_compra_recibida_lte_cantidad",
            ),
        ]

    @property
    def cantidad_pendiente(self):
        return self.cantidad - self.cantidad_recibida

    def __str__(self):
        return f"{self.descripcion} x {self.cantidad}"


class OrdenCompraRequisicion(BaseModel):
    """Relacion N:N entre OrdenCompra y RequisicionCompra
    (PLAN_CENTRO_APROBACIONES_DASHBOARD_COMPRAS.md #3): reemplaza el FK
    unico `OrdenCompra.requisicion` que existio brevemente (2026-09-26,
    retirado el mismo dia sin backfill -- 0 filas reales lo usaban).

    Modela:
      1 OrdenCompra  -> N RequisicionCompra (consolida varias requisiciones)
      1 RequisicionCompra -> N OrdenCompra (se consume en varias ordenes,
                                            mientras tenga saldo)

    `monto_asignado` es cuanto del `total_estimado` de esa Requisicion
    consume ESTA OrdenCompra -- usado por ProcurementBudgetControlService
    para calcular saldos (nunca se infiere de `total`/len(requisiciones),
    para soportar reparto no uniforme)."""

    uuid = models.UUIDField(default=uuid_module.uuid4, unique=True, db_index=True, editable=False)

    orden_compra = models.ForeignKey(
        OrdenCompra,
        on_delete=models.CASCADE,
        related_name="requisiciones_vinculadas",
        verbose_name=_("Orden de Compra"),
    )
    requisicion = models.ForeignKey(
        "compras_requisiciones.RequisicionCompra",
        on_delete=models.PROTECT,
        related_name="ordenes_compra_vinculadas",
        verbose_name=_("Requisicion"),
    )
    monto_asignado = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
        verbose_name=_("Monto Asignado"),
        help_text=_("Cuanto del total_estimado de la Requisicion consume esta Orden de Compra."),
    )

    class Meta(BaseModel.Meta):
        verbose_name = _("Requisicion Vinculada a Orden de Compra")
        verbose_name_plural = _("Requisiciones Vinculadas a Orden de Compra")
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["orden_compra"]),
            models.Index(fields=["requisicion"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["orden_compra", "requisicion"],
                name="unique_orden_compra_requisicion",
            ),
        ]

    def __str__(self):
        orden = self.orden_compra.numero_documento or f"OC-{self.orden_compra.consecutivo}"
        return f"{orden} ↔ {self.requisicion.numero_documento} (${self.monto_asignado})"


class RecepcionCompra(SedeAwareModel):
    """
    Evento de recepcion fisica de mercancia contra una OrdenCompra (F21).

    OrdenCompra != Recepcion: una orden puede recibirse en varios eventos
    parciales (RecepcionCompra #1, #2, ...) que se acumulan sobre
    ItemOrdenCompra.cantidad_recibida hasta completar la cantidad ordenada.
    Solo CONFIRMADA genera MovimientoInventario (via RecepcionCompraBusinessService
    + KardexService.registrar_movimiento) — BORRADOR es editable/sin efecto en
    stock, y una vez CONFIRMADA es inmutable (no se reversa automaticamente:
    ver documentacion/F21_RECEPCION_INVENTARIO.md sobre este limite de alcance).
    """

    class Estado(models.TextChoices):
        BORRADOR = "BORRADOR", _("Borrador")
        CONFIRMADA = "CONFIRMADA", _("Confirmada")
        ANULADA = "ANULADA", _("Anulada")

    # Tabla nueva sin datos historicos: se endurece sede a NOT NULL desde el
    # inicio (a diferencia de OrdenCompra, que necesito nullable->backfill->
    # harden por tener filas preexistentes). Por defecto toma la sede de la
    # orden de compra (ver RecepcionCompraBusinessService.crear_recepcion).
    sede = models.ForeignKey(
        "empresa.Sede",
        on_delete=models.PROTECT,
        related_name="%(app_label)s_%(class)s_related",
        verbose_name=_("Sede"),
        help_text=_("Sede que recibe la mercancia. Por defecto, la sede de la orden de compra."),
        null=False,
        blank=False,
        db_index=True,
    )

    uuid = models.UUIDField(default=uuid_module.uuid4, unique=True, db_index=True, editable=False)

    orden_compra = models.ForeignKey(
        OrdenCompra,
        on_delete=models.PROTECT,
        related_name="recepciones",
        verbose_name=_("Orden de Compra"),
    )

    fecha = models.DateField(verbose_name=_("Fecha de Recepcion"))

    estado = models.CharField(
        max_length=20,
        choices=Estado.choices,
        default=Estado.BORRADOR,
        db_index=True,
        verbose_name=_("Estado"),
    )

    usuario = models.ForeignKey(
        "perfil.Perfil",
        on_delete=models.PROTECT,
        related_name="recepciones_compra",
        verbose_name=_("Usuario que Recibe"),
    )

    observaciones = models.TextField(blank=True, verbose_name=_("Observaciones"))

    class Meta(BaseModel.Meta):
        verbose_name = _("Recepcion de Compra")
        verbose_name_plural = _("Recepciones de Compra")
        ordering = ["-fecha", "-id"]
        indexes = [
            models.Index(fields=["orden_compra"]),
            models.Index(fields=["estado"]),
        ]

    def __str__(self):
        orden = self.orden_compra.numero_documento or f"OC-{self.orden_compra.consecutivo}"
        return f"Recepcion del {self.fecha} - {orden} ({self.get_estado_display()})"


class RecepcionCompraItem(BaseModel):
    """Linea de recepcion: cuanto se recibio de un ItemOrdenCompra en este evento."""

    uuid = models.UUIDField(default=uuid_module.uuid4, unique=True, db_index=True, editable=False)

    recepcion = models.ForeignKey(
        RecepcionCompra,
        on_delete=models.CASCADE,
        related_name="items",
        verbose_name=_("Recepcion"),
    )

    item_orden_compra = models.ForeignKey(
        ItemOrdenCompra,
        on_delete=models.PROTECT,
        related_name="recepciones_item",
        verbose_name=_("Item de Orden de Compra"),
    )

    cantidad_recibida = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
        verbose_name=_("Cantidad Recibida en este Evento"),
    )

    observaciones = models.TextField(blank=True, verbose_name=_("Observaciones"))

    class Meta(BaseModel.Meta):
        verbose_name = _("Item de Recepcion de Compra")
        verbose_name_plural = _("Items de Recepcion de Compra")
        ordering = ["id"]
        indexes = [
            models.Index(fields=["item_orden_compra"]),
        ]

    def __str__(self):
        return f"{self.item_orden_compra_id}: +{self.cantidad_recibida}"
