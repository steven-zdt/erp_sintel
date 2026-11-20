# apps/facturas/models.py
"""
Modelos de facturación.

Al final del modulo: modelos de ingesta por correo (MailIngestionRun,
MailInboxState, DocumentProcessing, MailIngestionCandidate), Fase 6.
SSoT histórico: snapshots de emisor/receptor al momento de emisión.
"""

import logging
import uuid
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.serializers.json import DjangoJSONEncoder
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.core.models import BaseModel
from apps.facturas.choices.ambito_plantilla import AMBITOS_PLANTILLA_FACTURA

logger = logging.getLogger(__name__)


class PlantillaFactura(BaseModel):
    """
    Plantilla de gobernanza de una factura segun su naturaleza (venta / compra): que se exige al
    registrar su pago, que fechas de pago se admiten y cuando se anula. Sus `parametros` (JSON, ver
    services/plantilla_parametros.py) se editan desde la UI sin tocar codigo.

    Una plantilla activa por ambito (GENERAL o una naturaleza). Duplicar crea una version nueva;
    cada factura guarda una copia (`Factura.plantilla_snapshot`), asi editarla no altera las
    facturas ya cargadas.
    """

    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False, db_index=True)
    nombre = models.CharField(max_length=120)
    version = models.PositiveIntegerField(default=1)
    descripcion = models.TextField(blank=True, default="")
    ambito = models.CharField(max_length=30, choices=AMBITOS_PLANTILLA_FACTURA, default="GENERAL")
    parametros = models.JSONField(default=dict)
    activa = models.BooleanField(default=False, db_index=True)
    vigente_desde = models.DateField(null=True, blank=True)

    class Meta(BaseModel.Meta):
        verbose_name = _("Plantilla de factura")
        verbose_name_plural = _("Plantillas de factura")
        ordering = ["-activa", "nombre", "-version"]
        constraints = [
            models.UniqueConstraint(
                fields=["nombre", "version"], name="uniq_plantilla_factura_nombre_version"
            ),
            models.UniqueConstraint(
                fields=["ambito"],
                condition=models.Q(activa=True),
                name="uniq_plantilla_factura_activa_por_ambito",
            ),
        ]

    def __str__(self):
        return f"{self.nombre} v{self.version}"


class Factura(BaseModel):
    class TipoFactura(models.TextChoices):
        FE = "FE", _("Factura Electrónica")
        NC = "NC", _("Nota Crédito")
        ND = "ND", _("Nota Débito")

    class Estado(models.TextChoices):
        BORRADOR = "BORRADOR", _("Borrador")
        ENVIADA = "ENVIADA", _("Enviada")
        ACEPTADA = "ACEPTADA", _("Aceptada")
        RECHAZADA = "RECHAZADA", _("Rechazada")
        # FISCAL-03: distingue "la DIAN rechazo el documento" (RECHAZADA,
        # respuesta real recibida) de "el intento de transmision fallo antes
        # de obtener una respuesta" (timeout, adaptador no configurado, error
        # de red -- ver ElectronicDocumentTransportPort.send(), FISCAL-02).
        ERROR_TRANSMISION = "ERROR_TRANSMISION", _("Error de transmisión")
        ANULADA = "ANULADA", _("Anulada")

    class EstadoPago(models.TextChoices):
        NO_PAGADA = "NO_PAGADA", _("No Pagada")
        PAGO_PARCIAL = "PAGO_PARCIAL", _("Pago Parcial")
        PAGADA = "PAGADA", _("Pagada")

    # Naturaleza frente a la empresa (compra/venta)
    class Naturaleza(models.TextChoices):
        VENTA = "VENTA", _("Venta (emitida por la empresa)")
        COMPRA = "COMPRA", _("Compra (recibida por la empresa)")

    # Clasificación de lo facturado (según ítems)
    class Categoria(models.TextChoices):
        PRODUCTO = "PRODUCTO", _("Productos")
        SERVICIO = "SERVICIO", _("Servicios")
        MIXTO = "MIXTO", _("Mixto")

    # Origen del documento (Facturas Hub FASE 7): distingue una Factura
    # empujada por Ventas (crear_factura_desde_venta(), nunca pasa por
    # guardar_desde_dto()) de una importada desde XML externo
    # (guardar_desde_dto(), unico punto de persistencia de ambos endpoints
    # de upload -- ver docs/facturas/FACTURAS_HUB_BASELINE.md §1/§9).
    class Origen(models.TextChoices):
        INTERNO = "INTERNO", _("Interno (generado por Ventas en SINTEL)")
        EXTERNO = "EXTERNO", _("Externo (importado desde XML)")

    # Sistema que produjo el documento (Facturas Hub FASE 8). Deliberadamente
    # NO se infiere del contenido del XML (el Anexo Tecnico no garantiza un
    # campo confiable para eso sin evidencia real) -- queda DESCONOCIDO salvo
    # que el DTO de origen lo declare explicitamente. Nunca se usa como
    # regla fiscal (solo informativo/trazabilidad).
    class SourceSystem(models.TextChoices):
        SINTEL = "SINTEL", _("SINTEL (generado internamente)")
        SIIGO = "SIIGO", _("Siigo")
        OTRO_FACTURADOR = "OTRO_FACTURADOR", _("Otro facturador electrónico")
        MANUAL = "MANUAL", _("Cargado manualmente")
        DESCONOCIDO = "DESCONOCIDO", _("Desconocido")
        # PLAN_FACTURAS_IMPORTACION_LISTADOS_DIAN LOOP 7: Factura creada como
        # "pendiente de completar" desde una fila de listado DIAN (CSV/XLS/
        # XLSX, FacturaImportRow) -- NUNCA tiene FacturaAnexos.ubl_xml (no
        # hay UBL real detras, solo el renglon del manifiesto). Distingue
        # este origen de un XML real importado (SIIGO/OTRO_FACTURADOR/
        # DESCONOCIDO si implican que SI hubo un XML).
        DIAN_LISTADO = "DIAN_LISTADO", _("Listado DIAN (manifiesto, sin XML)")

    # Identificador único (v3.7.1: requerido para API lookup)
    uuid = models.UUIDField(
        default=uuid.uuid4,
        editable=False,
        unique=True,
        db_index=True,
        verbose_name=_("UUID"),
        help_text=_("Identificador único universal (usado en API URLs)"),
        null=False,
        blank=False,
    )

    # Información básica
    numero = models.CharField(
        max_length=200,
        unique=True,
        verbose_name=_("Número de Factura"),
        help_text=_(
            "Numero UBL: puede ser alfanumerico (FAxxxx) o hash SHA256 (96 chars). Max real encontrado: 96."
        ),
    )
    prefijo = models.CharField(max_length=10, blank=True, null=True, verbose_name=_("Prefijo"))
    consecutivo = (
        models.BigIntegerField(  # numeros reales de 10 digitos (TV4310310207) no caben en 32 bits
            verbose_name=_("Consecutivo"),
            help_text=_(
                "Consecutivo INTERNO (Origen.INTERNO). Para Origen.EXTERNO vale 0 "
                '(sentinel de "no aplica", nunca un consecutivo real -- ver REM-P3-08). '
                'La identidad fiscal real de la factura es siempre "numero", no este campo.'
            ),
        )
    )

    tipo = models.CharField(
        max_length=2, choices=TipoFactura.choices, default=TipoFactura.FE, verbose_name=_("Tipo")
    )
    estado = models.CharField(
        max_length=20, choices=Estado.choices, default=Estado.BORRADOR, verbose_name=_("Estado")
    )
    estado_pago = models.CharField(
        max_length=20,
        choices=EstadoPago.choices,
        default=EstadoPago.NO_PAGADA,
        verbose_name=_("Estado de Pago"),
    )

    # Naturaleza frente a la empresa y categoría de la operación
    # # WARNING: v2.60: Se calcula automáticamente comparando NIT del emisor con NIT de la empresa (SSoT)
    naturaleza = models.CharField(
        max_length=10,
        choices=Naturaleza.choices,
        null=True,
        blank=True,
        verbose_name=_("Naturaleza (venta/compra)"),
        help_text=_(
            "VENTA si la empresa es emisora; COMPRA si la empresa es receptora. Se calcula automáticamente en importación UBL comparando NITs normalizados."
        ),
    )
    origen = models.CharField(
        max_length=10,
        choices=Origen.choices,
        default=Origen.EXTERNO,
        db_index=True,
        verbose_name=_("Origen del documento"),
        help_text=_(
            "INTERNO si se generó desde una Venta de SINTEL; EXTERNO si se importó desde un XML."
        ),
    )
    source_system = models.CharField(
        max_length=20,
        choices=SourceSystem.choices,
        default=SourceSystem.DESCONOCIDO,
        verbose_name=_("Sistema de origen"),
        help_text=_("Solo informativo/trazabilidad -- nunca se usa como regla fiscal."),
    )
    categoria = models.CharField(
        max_length=10,
        choices=Categoria.choices,
        default=Categoria.SERVICIO,
        verbose_name=_("Categoría (producto/servicio/mixto)"),
    )

    # UBL/DIAN metadatos
    ubl_version = models.CharField(
        max_length=10, blank=True, null=True, verbose_name=_("UBL Version")
    )
    customization_id = models.CharField(
        max_length=50, blank=True, null=True, verbose_name=_("CustomizationID")
    )
    profile_id = models.CharField(max_length=80, blank=True, null=True, verbose_name=_("ProfileID"))
    profile_execution_id = models.CharField(
        max_length=10, blank=True, null=True, verbose_name=_("ProfileExecutionID")
    )
    invoice_type_code = models.CharField(
        max_length=4, blank=True, null=True, verbose_name=_("InvoiceTypeCode")
    )

    # Fechas
    fecha_emision = models.DateTimeField(verbose_name=_("Fecha/hora de Emisión"))
    fecha_vencimiento = models.DateField(
        blank=True, null=True, verbose_name=_("Fecha de Vencimiento")
    )

    # Snapshot emisor (empresa al momento de emisión)
    emisor_nit = models.CharField(max_length=20, verbose_name=_("NIT Emisor"))
    emisor_razon_social = models.CharField(max_length=200, verbose_name=_("Razón Social Emisor"))
    emisor_direccion = models.CharField(
        max_length=300, blank=True, null=True, verbose_name=_("Dirección Emisor")
    )
    emisor_email = models.CharField(
        max_length=120, blank=True, null=True, verbose_name=_("Email Emisor")
    )
    emisor_telefono = models.CharField(
        max_length=40, blank=True, null=True, verbose_name=_("Teléfono Emisor")
    )
    emisor_actividad_ciiu = models.CharField(
        # Un emisor puede declarar varios codigos CIIU separados por ";" (ej. "3091;4541;4542;4649").
        max_length=64,
        blank=True,
        null=True,
        verbose_name=_("CIIU Emisor"),
    )

    # Snapshot receptor
    receptor_nit = models.CharField(max_length=20, verbose_name=_("NIT Receptor"))
    receptor_razon_social = models.CharField(
        max_length=200, verbose_name=_("Razón Social Receptor")
    )
    receptor_direccion = models.CharField(
        max_length=300, blank=True, null=True, verbose_name=_("Dirección Receptor")
    )
    receptor_email = models.CharField(
        max_length=120, blank=True, null=True, verbose_name=_("Email Receptor")
    )
    receptor_telefono = models.CharField(
        max_length=40, blank=True, null=True, verbose_name=_("Teléfono Receptor")
    )

    # Totales
    moneda = models.CharField(max_length=3, default="COP", verbose_name=_("Moneda"))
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

    # Modalidad del IVA (2026-11-18): AIU = el IVA va solo sobre la utilidad. La decide quien factura;
    # el ERP la reconoce con evidencia del XML (apps/facturas/services/aiu.py::detectar_modalidad_iva) y
    # lo dudoso queda en REVISAR hasta que un ADMIN la confirme con soporte. No cambia ningun monto.
    class ModalidadIva(models.TextChoices):
        NORMAL = "NORMAL", _("IVA normal")
        AIU = "AIU", _("IVA AIU (solo sobre la utilidad)")
        REVISAR = "REVISAR", _("Revisar: posible AIU")

    modalidad_iva = models.CharField(
        max_length=10,
        choices=ModalidadIva.choices,
        default=ModalidadIva.NORMAL,
        db_index=True,
        verbose_name=_("Modalidad del IVA"),
    )
    aiu_base_gravable = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name=_("Base gravable del IVA (AIU)"),
    )
    # {origen: AUTOMATICA|MANUAL, motivo, evidencias, historial: [...]}
    modalidad_iva_detalle = models.JSONField(default=dict, blank=True)
    # IVA (esquema 01) que declara el XML, separado de los demas impuestos de la cabecera (INC de telefonia,
    # impuesto a las bolsas...): `impuestos` los suma todos y solo el IVA es descontable/generado en el F-2593.
    # None = sin XML legible (p. ej. del listado DIAN, cuyo `impuestos` ya es solo IVA). 2026-11-20.
    iva_xml = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name=_("IVA segun el XML (esquema 01)"),
    )
    otros_impuestos_xml = models.JSONField(
        default=dict,
        blank=True,
        verbose_name=_("Otros impuestos del XML por esquema (no IVA)"),
    )
    # Municipio donde se presto el servicio (codigo DANE/DIVIPOLA, p. ej. 25175 Chia, 25754 Soacha). Define a que
    # municipio va el ICA de la venta en la hoja 2 del F-2593. Vacio = municipio de la empresa (comportamiento
    # previo). Solo con soporte de quien conoce la prestacion: el ERP no lo deduce. 2026-11-20.
    municipio_prestacion = models.CharField(
        max_length=5,
        blank=True,
        default="",
        verbose_name=_("Municipio de prestacion (codigo DANE)"),
    )
    # PLAN_SSOT_PAGOS_FACTURACION.md, Fase 1: SSoT real de lo abonado (antes solo vivia en
    # CuentasPagar/Cartera, que sincronizaban `estado_pago` hacia aca sin el detalle numerico).
    # `saldo` NO se persiste -- se deriva de `total - valor_pagado` (property, mas abajo) para que
    # nunca pueda desincronizarse de los dos valores que sí son la fuente real.
    valor_pagado = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
        verbose_name=_("Valor pagado"),
        help_text=_("Suma de los abonos registrados sobre esta factura."),
    )

    # Retenciones (v3.7.1: DEPRECATED - Movidas a Contabilidad.Retencion)

    # Formas de pago
    forma_pago = models.CharField(
        max_length=30, blank=True, null=True, verbose_name=_("Forma de pago")
    )
    medio_pago_codigo = models.CharField(
        max_length=10, blank=True, null=True, verbose_name=_("PaymentMeansCode")
    )
    payment_due_date = models.DateField(
        blank=True, null=True, verbose_name=_("Fecha límite de pago")
    )
    fecha_pago = models.DateField(
        blank=True,
        null=True,
        verbose_name=_("Fecha de Pago"),
        help_text=_(
            "Fecha real en la que se registro el pago (gestion manual) -- "
            "distinta de payment_due_date/fecha_vencimiento, que son plazos."
        ),
    )

    # Vinculación Contable (v3.7)

    # Vinculación Cotización (v3.9.3) — Soft reference
    cotizacion_uuid = models.UUIDField(
        null=True,
        blank=True,
        db_index=True,
        help_text=_("UUID de cotizacion vinculada (soft reference, permite orfandad)"),
    )
    # Snapshot numero cotizacion (v3.10.1) — Evita N+1 en listado Tabulator
    cotizacion_numero = models.CharField(
        max_length=100,
        null=True,
        blank=True,
        help_text=_("Numero de la cotizacion vinculada (snapshot para Zero Waste queries)"),
    )

    cliente_uuid = models.UUIDField(
        null=True,
        blank=True,
        db_index=True,
        help_text=_("UUID del cliente vinculado para facturas de venta"),
    )

    proveedor_uuid = models.UUIDField(
        null=True,
        blank=True,
        db_index=True,
        help_text=_("UUID del proveedor vinculado para facturas de compra"),
    )

    # DIAN / QR / CUFE y autorización
    # # WARNING: v2.60: Índice único para garantizar idempotencia en guardar_factura_desde_dto()
    # Django permite múltiples NULLs en campos únicos, así que esto garantiza unicidad cuando hay valor
    # # WARNING: v2.61.2: Pre-validación de idempotencia: fast_get_cufe() extrae CUFE con regex antes del parsing completo
    # Esto permite verificar duplicados en los primeros milisegundos sin cargar todo el XML en memoria
    cufe = models.CharField(
        max_length=200,  # max real encontrado: 96 chars. Ampliado para CUFEs largos futuros.
        blank=True,
        null=True,
        unique=True,  # # WARNING: CRÍTICO: Garantiza idempotencia por CUFE (clave legal de la DIAN)
        db_index=True,  # Índice adicional para búsquedas rápidas (usado por fast_get_cufe para pre-validación)
        verbose_name=_("CUFE"),
        help_text=_(
            "Código Único de Facturación Electrónica (clave legal de la DIAN para idempotencia). Usado para pre-validación rápida en batch processing."
        ),
    )
    qr_code = models.TextField(
        blank=True,
        null=True,
        verbose_name=_("QR raw"),
        help_text=_("Texto multilínea del código QR"),
    )
    qr_url = models.URLField(
        max_length=1024,
        blank=True,
        null=True,
        verbose_name=_("URL QR DIAN"),
        help_text=_("URL del código QR (puede ser muy larga)"),
    )
    autorizacion_numero = models.CharField(
        max_length=50, blank=True, null=True, verbose_name=_("Autorización DIAN")
    )
    autorizacion_prefijo = models.CharField(
        max_length=10, blank=True, null=True, verbose_name=_("Prefijo autorizado")
    )
    autorizacion_rango_desde = models.BigIntegerField(
        blank=True, null=True, verbose_name=_("Rango desde")
    )
    autorizacion_rango_hasta = models.BigIntegerField(
        blank=True, null=True, verbose_name=_("Rango hasta")
    )
    autorizacion_vigencia_inicio = models.DateField(
        blank=True, null=True, verbose_name=_("Vigencia inicio")
    )
    autorizacion_vigencia_fin = models.DateField(
        blank=True, null=True, verbose_name=_("Vigencia fin")
    )

    # Respuesta DIAN (ApplicationResponse) / estado de validación
    dian_validation_code = models.CharField(
        max_length=10, blank=True, null=True, verbose_name=_("Código Validación DIAN")
    )
    dian_validation_desc = models.CharField(
        max_length=500, blank=True, null=True, verbose_name=_("Descripción Validación")
    )
    dian_validation_fecha = models.DateField(
        blank=True, null=True, verbose_name=_("Fecha Validación")
    )
    dian_validation_hora = models.TimeField(
        blank=True, null=True, verbose_name=_("Hora Validación")
    )
    dian_response_xml = models.TextField(
        blank=True, null=True, verbose_name=_("ApplicationResponse XML")
    )

    # XML (# WARNING: DEPRECADO: usar FacturaAnexos.ubl_xml en su lugar)
    # Mantenido por compatibilidad durante migración
    xml_content = models.TextField(
        blank=True, null=True, verbose_name=_("XML UBL completo (Deprecado)")
    )
    # F26: xml_file_path removido -- auditoria de codigo real confirmo 0
    # escritores y 0 lectores en todo el repo (solo aparecia en admin.py sin
    # uso real), y 0 filas con dato en las 3 empresas del entorno
    # (SELECT COUNT(*) WHERE xml_file_path IS NOT NULL AND != '' = 0 en
    # home/qaisotest/shelltest1). Ver F26_FINDINGS.md y migracion
    # 0032_remove_factura_xml_file_path.py.

    # Sede — vinculacion para indicadores y KPIs por sede (DT-SEDE-02)
    sede = models.ForeignKey(
        "empresa.Sede",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="facturas",
        verbose_name=_("Sede"),
        help_text=_(
            "Sede de la empresa que emite o recibe la factura. "
            "Opcional — si no se asigna aplica a toda la empresa."
        ),
        db_index=True,
    )

    # Gobernanza: plantilla segun la naturaleza y copia congelada de sus reglas (la plantilla se
    # asigna al cargar la factura; nullable solo por las facturas anteriores a las plantillas)
    plantilla = models.ForeignKey(
        "facturas.PlantillaFactura",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="facturas",
        verbose_name=_("Plantilla de gobernanza"),
    )
    plantilla_snapshot = models.JSONField(
        null=True,
        blank=True,
        editable=False,
        verbose_name=_("Copia de las reglas de la plantilla"),
    )

    # created_at y updated_at heredados de BaseModel

    class Meta(BaseModel.Meta):
        verbose_name = _("Factura")
        verbose_name_plural = _("Facturas")
        ordering = ["-fecha_emision", "-consecutivo"]
        indexes = [
            models.Index(fields=["numero"]),
            models.Index(
                fields=["fecha_emision"],
                condition=models.Q(estado="ACEPTADA"),
                name="idx_fact_aceptadas_fecha",
            ),
            models.Index(fields=["fecha_emision"]),
            models.Index(fields=["estado"]),
            models.Index(
                fields=["naturaleza"]
            ),  # # WARNING: v2.60: Índice para filtrar por VENTA/COMPRA
            # # WARNING: v2.60: cufe tiene unique=True y db_index=True, no necesita índice adicional aquí
            models.Index(fields=["cliente_uuid"], name="idx_fact_cliente_uuid"),
            models.Index(fields=["proveedor_uuid"], name="idx_fact_prov_uuid"),
        ]
        # El UniqueConstraint (empresa, numero) del CRM sobra: `numero` ya es
        # unique=True y garantiza la idempotencia de crear_factura_desde_venta().

    @property
    def tiene_nota_credito(self) -> bool:
        """Verifica si la factura tiene una nota crédito asociada."""
        return hasattr(self, "nota_credito")

    @property
    def saldo(self) -> Decimal:
        """Fase 1 de PLAN_SSOT_PAGOS_FACTURACION.md: derivado de total - valor_pagado, nunca
        persistido (evita que se desincronice de los 2 campos que sí son la fuente real).
        Nunca negativo: un abono no puede exceder el total (lo valida el servicio de pago)."""
        return max(self.total - self.valor_pagado, Decimal("0.00"))

    # WARNING: [ARQ-C1] Las 3 properties de retencion delegan en RetencionesService
    # (Pull Model, ADR-001) en vez de consultar apps.contabilidad.models.Retencion
    # directamente.

    @property
    def total_retencion_fuente(self) -> Decimal:
        """Lee RETEFUENTE desde Contabilidad via RetencionesService (v3.7.1 Pull Model)."""
        if not self.pk:
            return Decimal("0.00")
        try:
            from apps.contabilidad.services.retenciones_service import RetencionesService

            return RetencionesService.total_retenciones_por_documento(
                documento_origen_app="facturas",
                documento_origen_modelo="Factura",
                documento_origen_id=self.id,
                tipo="RETEFUENTE",
            )
        except Exception:
            # Hallazgo Batch 2 (mision UI/UX, mismo patron que GASTOS-02): un
            # fallo real de RetencionesService era indistinguible de "sin
            # retencion" -- ahora queda en logs (ERROR REAL -> ERROR EXPLICITO).
            logger.exception(
                "total_retencion_fuente: fallo leyendo RetencionesService (factura_id=%s)", self.id
            )
            return Decimal("0.00")

    @property
    def total_reteica(self) -> Decimal:
        """Lee RETEICA desde Contabilidad via RetencionesService (v3.7.1 Pull Model)."""
        if not self.pk:
            return Decimal("0.00")
        try:
            from apps.contabilidad.services.retenciones_service import RetencionesService

            return RetencionesService.total_retenciones_por_documento(
                documento_origen_app="facturas",
                documento_origen_modelo="Factura",
                documento_origen_id=self.id,
                tipo="RETEICA",
            )
        except Exception:
            logger.exception(
                "total_reteica: fallo leyendo RetencionesService (factura_id=%s)", self.id
            )
            return Decimal("0.00")

    @property
    def total_reteiva(self) -> Decimal:
        """Lee RETEIVA desde Contabilidad via RetencionesService (v3.7.1 Pull Model)."""
        if not self.pk:
            return Decimal("0.00")
        try:
            from apps.contabilidad.services.retenciones_service import RetencionesService

            return RetencionesService.total_retenciones_por_documento(
                documento_origen_app="facturas",
                documento_origen_modelo="Factura",
                documento_origen_id=self.id,
                tipo="RETEIVA",
            )
        except Exception:
            logger.exception(
                "total_reteiva: fallo leyendo RetencionesService (factura_id=%s)", self.id
            )
            return Decimal("0.00")

    # Nota (reestructuracion arquitectonica v4.0.0 F2 -- "Facturas = document
    # store"): se removieron `total_pagado_bancos`/`saldo_pendiente`
    # (Pull Model v3.11.0, ADR-001) junto con `BancosBridge`
    # (services/selectors.py) -- Facturas ya no consulta Bancos. Era
    # exactamente la direccion de dependencia inversa a la deseada (Bancos
    # debe leer Facturas, nunca al reves). 0 consumidores externos ni tests
    # dependian de estas properties (verificado por grep repo-wide antes de
    # remover). `estado_pago` sigue existiendo como campo manual simple, sin
    # logica automatica que dependa de conciliacion bancaria.

    def __str__(self):
        cufe_str = f" | {self.cufe}" if self.cufe else ""
        return f"{self.numero}{cufe_str}"

    def save(self, *args, **kwargs):
        if self.consecutivo is None:
            self.consecutivo = 0
        if not self.fecha_emision:
            # Solo un documento INTERNO (lo emite SINTEL ahora) nace con la fecha de hoy. Uno externo (XML,
            # correo, carga) jamas: la fecha de emision es un dato fiscal que solo sale del documento.
            if self.origen != self.Origen.INTERNO:
                raise ValidationError(
                    {"fecha_emision": "La fecha de emision es obligatoria y no se puede inferir."}
                )
            self.fecha_emision = timezone.now()
        if self.total is None or self.total == Decimal("0.00"):
            self.total = (self.subtotal or Decimal("0.00")) + (self.impuestos or Decimal("0.00"))
        super().save(*args, **kwargs)


class ItemFactura(BaseModel):
    class TipoItemInventario(models.TextChoices):
        PRODUCTO = "PRODUCTO", _("Producto de Inventario")
        SERVICIO = "SERVICIO", _("Servicio de Inventario")

    uuid = models.UUIDField(
        default=uuid.uuid4,
        editable=False,
        unique=True,
        db_index=True,
        verbose_name=_("UUID"),
        help_text=_("Identificador publico del item de factura"),
    )
    factura = models.ForeignKey(
        Factura, on_delete=models.CASCADE, related_name="items", verbose_name=_("Factura")
    )

    # UBL: ID de línea y codificación estándar si existe
    linea_id = models.CharField(
        max_length=10, blank=True, null=True, verbose_name=_("ID línea UBL")
    )
    codigo = models.CharField(
        max_length=50, blank=True, null=True, verbose_name=_("Código del ítem")
    )
    descripcion = models.CharField(max_length=500, verbose_name=_("Descripción"))

    # Referencia blanda hacia Inventario (no FK, respeta snapshot documental)
    item_inventario_uuid = models.UUIDField(
        null=True,
        blank=True,
        db_index=True,
        help_text=_("UUID del Producto o Servicio de Inventario. Referencia soft, sin FK."),
    )
    item_inventario_tipo = models.CharField(
        max_length=10,
        choices=TipoItemInventario.choices,
        null=True,
        blank=True,
        help_text=_("Tipo de item de inventario referenciado."),
    )
    item_inventario_codigo = models.CharField(
        max_length=50,
        null=True,
        blank=True,
        help_text=_("Snapshot del codigo de inventario al momento de vincular."),
    )

    cantidad = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("1.00"),
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    unidad_medida = models.CharField(
        max_length=10,
        default="UND",
        verbose_name=_("Unidad de Medida"),
        help_text=_("Ej: UN, ZZ, UND"),
    )
    valor_unitario = models.DecimalField(
        max_digits=15, decimal_places=2, validators=[MinValueValidator(Decimal("0.00"))]
    )

    porcentaje_iva = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    valor_iva = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
    )

    # PLAN_ACCION_AUDITORIA_FACTURAS.md Fase 2 (decision del usuario 2026-11-03): codigo crudo de
    # cbc:TaxExemptionReasonCode del XML UBL, SIN interpretar -- el sistema hoy no puede distinguir
    # EXENTA/EXCLUIDA/NO_GRAVADA entre si (las 3 se ven igual, 0 % de IVA) sin este dato. Clasificarlo
    # requiere el mapeo de codigos DIAN confirmado por el contador (ver CONTRATO_DATOS_FISCALES.md);
    # mientras tanto se guarda tal cual, vacio si el XML no lo trae.
    codigo_exencion_iva = models.CharField(
        max_length=10,
        blank=True,
        default="",
        verbose_name=_("Código de Exención de IVA (DIAN, sin clasificar)"),
        help_text=_(
            "cbc:TaxExemptionReasonCode del XML tal cual, sin interpretar. Vacío si el "
            "documento no lo trae."
        ),
    )

    # Retenciones por ítem (v3.7.1: DEPRECATED - Movidas a Contabilidad.Retencion)
    porcentaje_retefuente = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
        null=True,
        blank=True,
        editable=False,
        verbose_name=_("% Retención Fuente [DEPRECATED v3.7.1]"),
    )
    valor_retefuente = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
        null=True,
        blank=True,
        editable=False,
        verbose_name=_("Valor Retención Fuente [DEPRECATED v3.7.1]"),
    )
    porcentaje_reteiva = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
        null=True,
        blank=True,
        editable=False,
        verbose_name=_("% ReteIVA [DEPRECATED v3.7.1]"),
    )
    valor_reteiva = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
        null=True,
        blank=True,
        editable=False,
        verbose_name=_("Valor ReteIVA [DEPRECATED v3.7.1]"),
    )
    porcentaje_reteica = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
        null=True,
        blank=True,
        editable=False,
        verbose_name=_("% ReteICA [DEPRECATED v3.7.1]"),
    )
    valor_reteica = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
        null=True,
        blank=True,
        editable=False,
        verbose_name=_("Valor ReteICA [DEPRECATED v3.7.1]"),
    )

    subtotal = models.DecimalField(
        max_digits=15, decimal_places=2, validators=[MinValueValidator(Decimal("0.00"))]
    )
    total = models.DecimalField(
        max_digits=15, decimal_places=2, validators=[MinValueValidator(Decimal("0.00"))]
    )

    # Derivación: servicio vs producto (heurística por unitCode y/o keywords)
    es_servicio = models.BooleanField(default=False, verbose_name=_("¿Es servicio?"))

    orden = models.IntegerField(default=1, verbose_name=_("Orden"))

    class Meta(BaseModel.Meta):
        verbose_name = _("Ítem de Factura")
        verbose_name_plural = _("Ítems de Factura")
        ordering = ["factura", "orden"]

    def __str__(self):
        return f"{self.factura.numero} - {self.descripcion[:50]}"

    def save(self, *args, **kwargs):
        self.subtotal = (self.cantidad or Decimal("0.00")) * (
            self.valor_unitario or Decimal("0.00")
        )
        # El IVA que trae el documento manda (en una factura con AIU va solo sobre la utilidad); se calcula
        # subtotal x tarifa solo si no vino (None, o el 0 por defecto con una tarifa mayor que 0).
        if not self.valor_iva:
            self.valor_iva = (self.subtotal or Decimal("0.00")) * (
                (self.porcentaje_iva or Decimal("0.00")) / Decimal("100.00")
            )
        self.total = (self.subtotal or Decimal("0.00")) + (self.valor_iva or Decimal("0.00"))
        # Heurística simple: unitCode 'ZZ' suele usarse en servicios (ajustable por catálogo propio)
        if self.unidad_medida and self.unidad_medida.upper() in {"ZZ"}:
            self.es_servicio = True
        super().save(*args, **kwargs)

    # WARNING: [ARQ-C1] Delegar en RetencionesService (Pull Model, ADR-001) en vez de
    # consultar apps.contabilidad.models.Retencion directamente -- ver nota en
    # Factura.total_retencion_fuente.

    @property
    def total_retefuente_item(self) -> Decimal:
        """[v3.7.1 Backward Compat] Suma total de Retencion(tipo='RETEFUENTE') para este item."""
        if not self.pk:
            return self.valor_retefuente or Decimal("0.00")
        try:
            from apps.contabilidad.services.retenciones_service import RetencionesService

            return RetencionesService.total_retenciones_por_documento(
                documento_origen_app="facturas",
                documento_origen_modelo="ItemFactura",
                documento_origen_id=self.id,
                tipo="RETEFUENTE",
            )
        except Exception:
            logger.exception(
                "total_retefuente_item: fallo leyendo RetencionesService (item_factura_id=%s)",
                self.id,
            )
            return self.valor_retefuente or Decimal("0.00")

    @property
    def total_reteiva_item(self) -> Decimal:
        """[v3.7.1 Backward Compat] Suma total de Retencion(tipo='RETEIVA') para este item."""
        if not self.pk:
            return self.valor_reteiva or Decimal("0.00")
        try:
            from apps.contabilidad.services.retenciones_service import RetencionesService

            return RetencionesService.total_retenciones_por_documento(
                documento_origen_app="facturas",
                documento_origen_modelo="ItemFactura",
                documento_origen_id=self.id,
                tipo="RETEIVA",
            )
        except Exception:
            logger.exception(
                "total_reteiva_item: fallo leyendo RetencionesService (item_factura_id=%s)", self.id
            )
            return self.valor_reteiva or Decimal("0.00")

    @property
    def total_reteica_item(self) -> Decimal:
        """[v3.7.1 Backward Compat] Suma total de Retencion(tipo='RETEICA') para este item."""
        if not self.pk:
            return self.valor_reteica or Decimal("0.00")
        try:
            from apps.contabilidad.services.retenciones_service import RetencionesService

            return RetencionesService.total_retenciones_por_documento(
                documento_origen_app="facturas",
                documento_origen_modelo="ItemFactura",
                documento_origen_id=self.id,
                tipo="RETEICA",
            )
        except Exception:
            logger.exception(
                "total_reteica_item: fallo leyendo RetencionesService (item_factura_id=%s)", self.id
            )
            return self.valor_reteica or Decimal("0.00")


class FacturaAnexos(BaseModel):
    """
    Anexos de factura (XMLs grandes separados de la fila principal).

    # WARNING: OPTIMIZACIÓN: Evita cargar blobs en listados.
    # WARNING: ONE-TO-ONE: Una factura tiene un único registro de anexos.
    """

    factura = models.OneToOneField(
        Factura,
        on_delete=models.CASCADE,
        related_name="anexos",
        verbose_name=_("Factura"),
        help_text=_("Factura asociada"),
    )

    # UBL principal (invoice)
    ubl_xml = models.TextField(
        blank=True,
        null=True,
        verbose_name=_("XML UBL completo"),
        help_text=_("Contenido completo del XML UBL de la factura"),
    )

    # ApplicationResponse / AttachedDocument / otros adjuntos DIAN
    application_response_xml = models.TextField(
        blank=True,
        null=True,
        verbose_name=_("ApplicationResponse XML"),
        help_text=_("XML de respuesta de la DIAN (ApplicationResponse)"),
    )

    # PDF físico (representación gráfica de la factura)
    pdf_file = models.FileField(
        upload_to="facturas/pdfs/",
        null=True,
        blank=True,
        verbose_name=_("Archivo PDF"),
        help_text=_("Archivo PDF de la factura (representación gráfica)"),
    )

    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_("Fecha de Creación"))
    updated_at = models.DateTimeField(auto_now=True, verbose_name=_("Fecha de Actualización"))

    class Meta(BaseModel.Meta):
        verbose_name = _("Anexo de Factura")
        verbose_name_plural = _("Anexos de Factura")
        db_table = "facturas_factura_anexos"

    def __str__(self):
        return f"FacturaAnexos(factura={self.factura.numero})"


class NotaCredito(BaseModel):
    """
    Nota Crédito UBL 2.1 (una por factura). Idempotencia por CUDE.

    # WARNING: ONE-TO-ONE: Una factura tiene una única nota crédito.
    # WARNING: PROTECT: Evita borrar nota crédito al borrar factura accidentalmente.
    # WARNING: INMUTABILIDAD: Las notas crédito son documentos históricos (solo creación/eliminación).
    """

    uuid = models.UUIDField(
        default=uuid.uuid4,
        editable=False,
        unique=True,
        db_index=True,
        verbose_name=_("UUID"),
        help_text=_("Identificador publico de la nota credito"),
    )
    factura = models.OneToOneField(
        Factura,
        related_name="nota_credito",
        on_delete=models.PROTECT,  # # WARNING: Evita cascada accidental
        help_text=_("Factura a la que aplica esta Nota Crédito (1:1)."),
        verbose_name=_("Factura"),
    )

    numero = models.CharField(
        max_length=200,  # alineado con Factura.numero — puede ser hash UBL
        unique=True,
        verbose_name=_("Número de Nota Crédito"),
        help_text=_("Ej: NC135"),
    )
    cude = models.CharField(
        max_length=200,  # alineado con Factura.cufe
        blank=True,
        null=True,  # F26-006: permite multiples NC sin CUDE sin chocar la unique constraint (mismo patron que Factura.cufe)
        unique=True,
        verbose_name=_("CUDE"),
        help_text=_("Código Único de Documento Electrónico (identificador legal de la nota)"),
    )
    fecha_emision = models.DateTimeField(
        default=timezone.now, verbose_name=_("Fecha/hora de Emisión")
    )
    moneda = models.CharField(max_length=8, default="COP", verbose_name=_("Moneda"))

    # Totales (alineado a LegalMonetaryTotal del XML)
    subtotal = models.DecimalField(
        max_digits=18,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
        verbose_name=_("Subtotal"),
    )
    impuestos = models.DecimalField(
        max_digits=18,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
        verbose_name=_("Impuestos"),
    )
    total = models.DecimalField(
        max_digits=18,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
        verbose_name=_("Total"),
    )

    # Retenciones (v2.62: Reversión de retenciones en Nota Crédito)
    retefuente = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
        verbose_name=_("Retención en la Fuente"),
    )
    reteica = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
        verbose_name=_("ReteICA"),
    )
    reteiva = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
        verbose_name=_("ReteIVA"),
    )

    # Motivo y referencia a la factura original (redundancia para consultas rápidas)
    motivo = models.TextField(
        blank=True, default="", verbose_name=_("Motivo"), help_text=_("Motivo de la nota crédito")
    )
    ref_factura_numero = models.CharField(
        max_length=50,
        blank=True,
        default="",
        verbose_name=_("Número Factura Referenciada"),
        help_text=_("Número de la factura a la que aplica esta nota crédito"),
    )
    ref_factura_cufe = models.CharField(
        max_length=128,
        blank=True,
        default="",
        verbose_name=_("CUFE Factura Referenciada"),
        help_text=_("CUFE de la factura a la que aplica esta nota crédito"),
    )

    # XML almacenado para endpoint pesado dedicado
    xml_content = models.TextField(
        blank=True,
        default="",
        verbose_name=_("XML UBL completo"),
        help_text=_("Contenido completo del XML UBL de la nota crédito"),
    )

    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_("Creado"))
    updated_at = models.DateTimeField(auto_now=True, verbose_name=_("Actualizado"))

    class Meta(BaseModel.Meta):
        verbose_name = _("Nota Crédito")
        verbose_name_plural = _("Notas Crédito")
        ordering = ["-fecha_emision", "-created_at"]
        indexes = [
            models.Index(fields=["cude"]),
            models.Index(fields=["numero"]),
            models.Index(fields=["fecha_emision"]),
            models.Index(fields=["factura"]),
        ]
        constraints = [
            # # WARNING: COHERENCIA: Si se declara ref CUFE/número, deberían coincidir con la factura
            # (validación en service layer; aquí se omite constraint complejo por portabilidad)
        ]

    def __str__(self):
        return f"NC {self.numero} | {self.cude}"

    @property
    def factura_original(self):
        """Alias de compatibilidad para la factura afectada por la nota credito."""
        return self.factura

    # Diferencia de pesos que se perdona al comparar la nota con la factura (redondeo del emisor).
    TOLERANCIA_ANULACION = Decimal("50")

    @classmethod
    def cubre_total(cls, total_nota, total_factura) -> bool:
        """True si la nota credito cubre todo el valor de la factura (anulacion total)."""
        return bool(total_factura) and total_nota >= total_factura - cls.TOLERANCIA_ANULACION

    @property
    def anula_factura(self) -> bool:
        return self.cubre_total(self.total, self.factura.total)


class ItemNotaCredito(BaseModel):
    """
    Linea de Nota Credito (CreditNoteLine UBL). Espejo minimo de ItemFactura --
    mismo patron de referencia soft hacia Inventario (item_inventario_uuid,
    sin FK real), sin los campos de retencion por linea (ya deprecados en
    ItemFactura y no requeridos aqui: las retenciones de NC se manejan a nivel
    de cabecera, ver NotaCredito.retefuente/reteica/reteiva).
    """

    class TipoItemInventario(models.TextChoices):
        PRODUCTO = "PRODUCTO", _("Producto de Inventario")
        SERVICIO = "SERVICIO", _("Servicio de Inventario")

    uuid = models.UUIDField(
        default=uuid.uuid4,
        editable=False,
        unique=True,
        db_index=True,
        verbose_name=_("UUID"),
        help_text=_("Identificador publico del item de nota credito"),
    )
    nota_credito = models.ForeignKey(
        NotaCredito,
        on_delete=models.CASCADE,
        related_name="items",
        verbose_name=_("Nota Credito"),
    )

    # UBL: ID de linea y codificacion estandar si existe
    linea_id = models.CharField(
        max_length=10, blank=True, null=True, verbose_name=_("ID linea UBL")
    )
    codigo = models.CharField(
        max_length=50, blank=True, null=True, verbose_name=_("Codigo del item")
    )
    descripcion = models.CharField(max_length=500, verbose_name=_("Descripcion"))

    # Referencia blanda hacia Inventario (no FK, respeta snapshot documental) --
    # mismo patron que ItemFactura.item_inventario_uuid. Se resuelve por
    # coincidencia de codigo contra el catalogo de Producto al momento de
    # importar la NC (ver FacturaBusinessService.guardar_desde_dto).
    item_inventario_uuid = models.UUIDField(
        null=True,
        blank=True,
        db_index=True,
        help_text=_("UUID del Producto o Servicio de Inventario. Referencia soft, sin FK."),
    )
    item_inventario_tipo = models.CharField(
        max_length=10,
        choices=TipoItemInventario.choices,
        null=True,
        blank=True,
        help_text=_("Tipo de item de inventario referenciado."),
    )
    item_inventario_codigo = models.CharField(
        max_length=50,
        null=True,
        blank=True,
        help_text=_("Snapshot del codigo de inventario al momento de vincular."),
    )

    cantidad = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("1.00"),
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    unidad_medida = models.CharField(
        max_length=10, default="UND", verbose_name=_("Unidad de Medida")
    )
    valor_unitario = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
    )

    porcentaje_iva = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    valor_iva = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
    )

    subtotal = models.DecimalField(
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

    es_servicio = models.BooleanField(default=False, verbose_name=_("Es servicio?"))
    orden = models.IntegerField(default=1, verbose_name=_("Orden"))

    class Meta(BaseModel.Meta):
        verbose_name = _("Item de Nota Credito")
        verbose_name_plural = _("Items de Nota Credito")
        ordering = ["nota_credito", "orden"]

    def __str__(self):
        return f"{self.nota_credito.numero} - {self.descripcion[:50]}"

    def save(self, *args, **kwargs):
        """Calcula total automáticamente si no está definido."""
        if self.total is None or self.total == Decimal("0.00"):
            self.total = (self.subtotal or Decimal("0.00")) + (self.valor_iva or Decimal("0.00"))
        super().save(*args, **kwargs)


class TransmisionFactura(BaseModel):
    """
    Historial de intentos de transmision de una Factura al transporte
    electronico (FISCAL-02A) -- una fila por cada llamada real a
    `ElectronicDocumentTransportPort.send()`, sin importar si el adaptador
    detras es `MockTransportAdapter` (hoy, unico usado en desarrollo) o un
    adaptador real en el futuro. Complementa (no reemplaza) `Factura.estado`
    -- ese sigue siendo el ancla de idempotencia real (FISCAL-03/04); esta
    tabla es la traza de auditoria de CADA intento, incluyendo reintentos.

    `environment` separa "fue una transmision simulada o real" del `status`
    en si (decision del usuario, FISCAL-02A: "status=ACCEPTED,
    environment=TEST" es mas limpio que inflar el enum de estados con
    sufijos "_TEST").
    """

    class Environment(models.TextChoices):
        TEST = "TEST", _("Prueba / Simulado")
        PRODUCTION = "PRODUCTION", _("Producción")

    class Status(models.TextChoices):
        PENDIENTE = "PENDIENTE", _("Pendiente de respuesta")
        ACEPTADO = "ACEPTADO", _("Aceptado")
        RECHAZADO = "RECHAZADO", _("Rechazado")
        ERROR_TRANSMISION = "ERROR_TRANSMISION", _("Error de transmisión")
        AMBIGUO = "AMBIGUO", _("Ambiguo (timeout/error de red, sin confirmar)")

    factura = models.ForeignKey(Factura, on_delete=models.CASCADE, related_name="transmisiones")

    # WARNING: no declarar un segundo campo "uuid" en esta clase: dentro del
    # cuerpo de la clase, "uuid" (nombre) queda ligado al campo, tapando el
    # modulo `import uuid` para las lineas siguientes -- transmission_id ya
    # cumple el mismo rol (identificador publico unico, lookup_field de API).
    transmission_id = models.UUIDField(
        default=uuid.uuid4,
        unique=True,
        db_index=True,
        editable=False,
        help_text=_(
            "Identificador propio del intento (SSoT interno, independiente del track_id del proveedor)."
        ),
    )
    environment = models.CharField(max_length=20, choices=Environment.choices)
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.PENDIENTE, db_index=True
    )

    submitted_at = models.DateTimeField(auto_now_add=True)
    responded_at = models.DateTimeField(null=True, blank=True)

    track_id = models.CharField(
        max_length=128,
        blank=True,
        null=True,
        help_text=_("track_id/XmlDocumentKey del proveedor, si aplica."),
    )
    response_code = models.CharField(max_length=20, blank=True, null=True)
    response_message = models.TextField(blank=True, default="")
    raw_response = models.TextField(
        blank=True, default="", help_text=_("Cuerpo crudo de la respuesta -- nunca secretos.")
    )

    class Meta(BaseModel.Meta):
        verbose_name = _("Transmisión de Factura")
        verbose_name_plural = _("Transmisiones de Factura")
        ordering = ["-submitted_at"]
        indexes = [
            models.Index(fields=["factura", "-submitted_at"]),
        ]

    def __str__(self):
        return f"{self.factura.numero} [{self.environment}] {self.status} ({self.submitted_at:%Y-%m-%d %H:%M})"


# Backward-compat alias for legacy imports in tests and old modules.
NaturalezaFactura = Factura.Naturaleza

# SINTEL v3.5 Secure Update Configuration Sets
MANUAL_EDITABLE_FIELDS = [
    "estado",
    "estado_pago",
    "categoria",
    "fecha_vencimiento",
    "payment_due_date",
    "fecha_pago",
    "forma_pago",
    "medio_pago_codigo",
    # F26: 'orden_compra' removido -- campo fantasma, Factura nunca lo tuvo
    # (confirmado por auditoria de codigo real, ver F26_FINDINGS.md). Un PATCH
    # que lo incluyera habria llegado a factura.save(update_fields=[...,
    # 'orden_compra']) y Django lo hubiera rechazado con ValueError (campo
    # inexistente en el modelo) -- riesgo real de 500 nunca ejercitado.
    "cotizacion_uuid",
    "cotizacion_numero",
    "sede",  # [OSF Fase F11] antes solo informativa/reporting (DT-SEDE-02)
    "municipio_prestacion",  # ICA por municipio en el F-2593 (2026-11-20)
]

XML_IMMUTABLE_FIELDS = {
    "numero",
    "prefijo",
    "consecutivo",
    "tipo",
    "naturaleza",
    "origen",  # Facturas Hub FASE 7 -- refleja como se creo el documento, no editable
    "source_system",  # Facturas Hub FASE 8 -- idem, solo trazabilidad
    "fecha_emision",
    "emisor_nit",
    "emisor_razon_social",
    "emisor_direccion",
    "emisor_email",
    "emisor_telefono",
    "emisor_actividad_ciiu",
    "receptor_nit",
    "receptor_razon_social",
    "receptor_direccion",
    "receptor_email",
    "receptor_telefono",
    "moneda",
    "subtotal",
    "impuestos",
    "total",
    "cufe",
    "qr_code",
    "qr_url",
    "autorizacion_numero",
    "autorizacion_prefijo",
    "autorizacion_rango_desde",
    "autorizacion_rango_hasta",
    "autorizacion_vigencia_inicio",
    "autorizacion_vigencia_fin",
}


class FacturaImpuesto(BaseModel):
    class TipoImpuesto(models.TextChoices):
        IVA = "IVA", _("IVA")
        INC = "INC", _("Impuesto Nacional al Consumo")
        RETEFUENTE = "RETEFUENTE", _("Retencion en la Fuente")
        RETEIVA = "RETEIVA", _("Retencion de IVA")
        RETEICA = "RETEICA", _("Retencion de ICA")
        OTRO = "OTRO", _("Otro Impuesto")

    factura = models.ForeignKey(
        Factura,
        on_delete=models.CASCADE,
        related_name="impuestos_desglosados",
        verbose_name=_("Factura"),
    )
    tipo_impuesto = models.CharField(
        max_length=20, choices=TipoImpuesto.choices, verbose_name=_("Tipo de Impuesto")
    )
    porcentaje = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("0.00"), verbose_name=_("Porcentaje")
    )
    base_imponible = models.DecimalField(
        max_digits=15, decimal_places=2, default=Decimal("0.00"), verbose_name=_("Base Imponible")
    )
    valor_impuesto = models.DecimalField(
        max_digits=15, decimal_places=2, default=Decimal("0.00"), verbose_name=_("Valor Impuesto")
    )

    class Meta(BaseModel.Meta):
        verbose_name = _("Impuesto Desglosado")
        verbose_name_plural = _("Impuestos Desglosados")
        db_table = "factura_impuestos"

    def __str__(self):
        return f"{self.tipo_impuesto} ({self.porcentaje}%): {self.valor_impuesto}"


# ============================================================================
# IMPORTACION DE LISTADOS DIAN (PLAN_FACTURAS_IMPORTACION_LISTADOS_DIAN_CSV_XLS_XLSX_LOOP.md)
# ============================================================================
#
# Un listado DIAN (CSV/XLS/XLSX descargado del modulo "Historico") es un
# MANIFIESTO de documentos, no un XML UBL. FacturaImportBatch/FacturaImportRow
# son el expediente de staging de esa importacion -- deliberadamente
# SEPARADO de Factura/FacturaAnexos (LOOP 5: "No reutilizar DocumentProcessing
# ... Crear un expediente especifico"). Ninguna Factura se crea durante el
# preview; el commit solo crea una Factura "pendiente de completar"
# (source_system=DIAN_LISTADO, sin ubl_xml) cuando la fila trae evidencia
# minima suficiente (numero + ambos NIT) y no hace match con una ya
# existente -- ver services/import_batch_business_service.py.


class FacturaImportBatch(BaseModel):
    """
    Expediente de UNA importacion de listado DIAN (un archivo subido).


    """

    class Status(models.TextChoices):
        PREVIEW = "PREVIEW", _("Previsualizado")
        VALIDATING = "VALIDATING", _("Validando")
        READY = "READY", _("Listo para importar")
        PROCESSING = "PROCESSING", _("Procesando")
        COMPLETED = "COMPLETED", _("Completado")
        PARTIAL = "PARTIAL", _("Completado con errores")
        FAILED = "FAILED", _("Fallido")
        CANCELED = "CANCELED", _("Cancelado")

    class Source(models.TextChoices):
        DIAN_LIST = "DIAN_LIST", _("Listado DIAN (Histórico)")
        CARGA_HISTORICA = "CARGA_HISTORICA", _("Carga histórica de XML por ejercicio")

    uuid = models.UUIDField(
        default=uuid.uuid4,
        editable=False,
        unique=True,
        db_index=True,
        verbose_name=_("UUID"),
        help_text=_("Identificador único universal (usado en API URLs)"),
    )

    filename = models.CharField(max_length=255, verbose_name=_("Nombre de archivo"))
    format = models.CharField(max_length=10, verbose_name=_("Formato"), help_text=_("csv|xls|xlsx"))
    sha256 = models.CharField(
        max_length=64,
        db_index=True,
        verbose_name=_("SHA-256"),
        help_text=_("Hash del archivo original, usado para idempotencia (LOOP 8)."),
    )
    source = models.CharField(
        max_length=20,
        choices=Source.choices,
        default=Source.DIAN_LIST,
        verbose_name=_("Origen"),
    )
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.PREVIEW, verbose_name=_("Estado")
    )

    rows_total = models.PositiveIntegerField(default=0, verbose_name=_("Filas totales"))
    rows_valid = models.PositiveIntegerField(default=0, verbose_name=_("Filas válidas"))
    rows_invalid = models.PositiveIntegerField(default=0, verbose_name=_("Filas inválidas"))
    rows_created = models.PositiveIntegerField(
        default=0, verbose_name=_("Facturas creadas (pendientes)")
    )
    rows_matched = models.PositiveIntegerField(
        default=0, verbose_name=_("Filas conciliadas con factura existente")
    )
    rows_duplicate = models.PositiveIntegerField(default=0, verbose_name=_("Filas duplicadas"))

    created_by = models.ForeignKey(
        "perfil.Perfil",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="lotes_importacion_facturas",
        verbose_name=_("Creado por"),
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_("Fecha de creación"))
    finished_at = models.DateTimeField(
        null=True, blank=True, verbose_name=_("Fecha de finalización")
    )

    metadata = models.JSONField(
        default=dict,
        blank=True,
        verbose_name=_("Metadatos"),
        help_text=_("Mapeo de columnas detectado, advertencias del parser, hoja usada, etc."),
    )

    class Meta(BaseModel.Meta):
        verbose_name = _("Lote de Importación de Listado DIAN")
        verbose_name_plural = _("Lotes de Importación de Listados DIAN")
        db_table = "facturas_import_batch"
        indexes = [
            models.Index(fields=["status"], name="fact_imp_batch_status"),
        ]
        constraints = [
            # LOOP 8: dos cargas (concurrentes o no) del MISMO archivo para
            # cualquier momento colapsan en 1 solo expediente -- el segundo
            # intento de creacion choca contra esta constraint (IntegrityError)
            # y el caller debe recuperar el batch existente en su lugar.
            models.UniqueConstraint(fields=["sha256"], name="fact_imp_batch_unique_sha"),
        ]

    def __str__(self):
        return f"FacturaImportBatch({self.filename}, {self.status}, {self.rows_total} filas)"


class FacturaImportRow(BaseModel):
    """
    Una fila normalizada (DIANInvoiceListRow) dentro de un FacturaImportBatch.

    Conserva raw_data (la fila tal cual vino del archivo) y normalized_data
    (ver dian_list_contract.normalize_row()) por separado -- LOOP 5: "conserva
    la fila original y su normalizacion para auditoria. No guardar unicamente
    el resultado transformado."
    """

    class Status(models.TextChoices):
        PENDING = "PENDING", _("Pendiente")
        VALID = "VALID", _("Válida")
        INVALID = "INVALID", _("Inválida")
        MATCH_EXACT = "MATCH_EXACT", _("Coincidencia exacta (CUFE/CUDE)")
        MATCH_PROBABLE = "MATCH_PROBABLE", _("Coincidencia probable")
        NEW_PENDING_DOCUMENT = "NEW_PENDING_DOCUMENT", _("Nuevo documento pendiente")
        DUPLICATE_ROW = "DUPLICATE_ROW", _("Fila duplicada")
        REQUIRES_REVIEW = "REQUIRES_REVIEW", _("Requiere revisión manual")
        CREATED = "CREATED", _("Factura creada")
        FAILED = "FAILED", _("Error al procesar")

    uuid = models.UUIDField(
        default=uuid.uuid4,
        editable=False,
        unique=True,
        db_index=True,
        verbose_name=_("UUID"),
    )
    batch = models.ForeignKey(
        FacturaImportBatch,
        on_delete=models.CASCADE,
        related_name="rows",
        verbose_name=_("Lote"),
    )
    row_number = models.PositiveIntegerField(verbose_name=_("Número de fila"))

    raw_data = models.JSONField(
        verbose_name=_("Datos crudos"), help_text=_("Fila tal cual vino del archivo original.")
    )
    normalized_data = models.JSONField(
        default=dict,
        blank=True,
        verbose_name=_("Datos normalizados"),
        help_text=_("DIANInvoiceListRow normalizado (ver dian_list_contract.py)."),
    )

    status = models.CharField(
        max_length=25, choices=Status.choices, default=Status.PENDING, verbose_name=_("Estado")
    )
    match_type = models.CharField(
        max_length=25, blank=True, default="", verbose_name=_("Tipo de coincidencia")
    )
    matched_factura = models.ForeignKey(
        Factura,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="filas_importacion_listado",
        verbose_name=_("Factura conciliada/creada"),
    )
    error_code = models.CharField(
        max_length=50, blank=True, default="", verbose_name=_("Código de error")
    )
    error_message = models.TextField(blank=True, default="", verbose_name=_("Mensaje de error"))

    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_("Fecha de creación"))

    class Meta(BaseModel.Meta):
        verbose_name = _("Fila de Importación de Listado DIAN")
        verbose_name_plural = _("Filas de Importación de Listados DIAN")
        db_table = "facturas_import_row"
        indexes = [
            models.Index(fields=["batch", "row_number"], name="fact_imp_row_batch_rownum"),
            models.Index(fields=["batch", "status"], name="fact_imp_row_batch_status"),
        ]
        ordering = ["batch", "row_number"]

    def __str__(self):
        return (
            f"FacturaImportRow(batch={self.batch_id}, row={self.row_number}, status={self.status})"
        )


# ============================================================================
# INGESTA DE FACTURAS POR CORREO (Fase 6 -- services/maildigester)
# ============================================================================
# Las tareas Celery de services/maildigester/tasks.py escriben estos modelos
# explicitamente (sin signals). Diferencias con crm_sintel: uuid publico en
# runs y candidatos, autoria a perfil.Perfil, FK explicita al buzon en cada
# run (el CRM solo lo guardaba en search_criteria) y MailInboxState como
# OneToOne (antes FK + unique_together).


class MailIngestionRun(BaseModel):
    """Una ejecucion de ingesta (procesamiento directo) o de busqueda (staging de candidatos)."""

    class Status(models.TextChoices):
        PENDING = "PENDING", "PENDING"
        RUNNING = "RUNNING", "RUNNING"
        SEARCHING = "SEARCHING", "SEARCHING"  # busqueda por rango de fechas en curso
        READY_FOR_REVIEW = "READY_FOR_REVIEW", "READY_FOR_REVIEW"  # candidatos listos
        SUCCESS = "SUCCESS", "SUCCESS"
        PARTIAL_SUCCESS = "PARTIAL_SUCCESS", "PARTIAL_SUCCESS"  # errores, pero algo importado
        FAILED = "FAILED", "FAILED"
        CANCEL_REQUESTED = "CANCEL_REQUESTED", "CANCEL_REQUESTED"  # cancelacion cooperativa
        CANCELED = "CANCELED", "CANCELED"

    uuid = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    mailbox_config = models.ForeignKey(
        "empresa.MailInboxConfig",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ingestion_runs",
        verbose_name=_("Buzon"),
    )
    started_by = models.ForeignKey(
        "perfil.Perfil",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="mail_ingestion_runs",
        verbose_name=_("Iniciado por"),
    )
    started_at = models.DateTimeField(auto_now_add=True, verbose_name=_("Iniciado"))
    finished_at = models.DateTimeField(null=True, blank=True, verbose_name=_("Finalizado"))
    task_id = models.CharField(max_length=128, unique=True, verbose_name=_("ID Tarea Celery"))
    naturaleza = models.CharField(
        max_length=10,
        default=Factura.Naturaleza.VENTA,
        choices=Factura.Naturaleza.choices,
        verbose_name=_("Naturaleza"),
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
        verbose_name=_("Estado"),
    )
    counts = models.JSONField(
        default=dict,
        blank=True,
        verbose_name=_("Conteos"),
        help_text=_("Metricas: processed, xml_detected, imported, duplicates, errors, ..."),
    )
    summary = models.JSONField(default=dict, blank=True, verbose_name=_("Resumen"))
    search_criteria = models.JSONField(
        default=dict,
        blank=True,
        verbose_name=_("Criterios de busqueda"),
        help_text=_(
            "Runs de busqueda por rango de fechas: {date_from, date_to, limit_messages}. "
            "Vacio en el procesamiento directo."
        ),
    )

    class Meta(BaseModel.Meta):
        verbose_name = _("Ejecucion de ingesta por correo")
        verbose_name_plural = _("Ejecuciones de ingesta por correo")
        ordering = ("-started_at",)
        indexes = [models.Index(fields=["started_at"])]

    def __str__(self):
        return f"MailIngestionRun(task={self.task_id}, status={self.status})"


class MailInboxState(BaseModel):
    """
    Cursor incremental IMAP de un buzon: last_seen_uid NULL = primera ejecucion
    (historico completo desde UID 1); si existe, solo se procesan UIDs mayores.
    """

    mailbox_config = models.OneToOneField(
        "empresa.MailInboxConfig",
        on_delete=models.CASCADE,
        related_name="inbox_state",
        verbose_name=_("Buzon"),
    )
    last_seen_uid = models.BigIntegerField(
        null=True, blank=True, verbose_name=_("Ultimo UID procesado")
    )
    last_run_at = models.DateTimeField(null=True, blank=True, verbose_name=_("Ultima ejecucion"))
    total_processed = models.PositiveIntegerField(default=0, verbose_name=_("Total procesados"))

    class Meta(BaseModel.Meta):
        verbose_name = _("Estado de buzon IMAP")
        verbose_name_plural = _("Estados de buzon IMAP")

    def __str__(self):
        uid = self.last_seen_uid if self.last_seen_uid is not None else "NULL (historico)"
        return f"MailInboxState(config={self.mailbox_config_id}, last_uid={uid})"


class DocumentProcessing(BaseModel):
    """
    Resultado del Document Intake Service para UN documento de un run: responde
    "que paso con este XML" sin parsear MailIngestionRun.summary.
    `status`/`source` usan el vocabulario de services.document_intake.contracts.
    """

    class Status(models.TextChoices):
        SUCCESS = "SUCCESS", "SUCCESS"
        DUPLICATE = "DUPLICATE", "DUPLICATE"
        INVALID = "INVALID", "INVALID"
        REQUIRES_REVIEW = "REQUIRES_REVIEW", "REQUIRES_REVIEW"
        FAILED = "FAILED", "FAILED"
        PARTIAL = "PARTIAL", "PARTIAL"

    class Source(models.TextChoices):
        EMAIL = "EMAIL", "EMAIL"
        UPLOAD = "UPLOAD", "UPLOAD"
        API = "API", "API"
        IMPORT = "IMPORT", "IMPORT"

    run = models.ForeignKey(
        MailIngestionRun,
        on_delete=models.CASCADE,
        related_name="documents",
        verbose_name=_("Ejecucion de ingesta"),
    )
    document_id = models.CharField(
        max_length=64,
        blank=True,
        default="",
        db_index=True,
        help_text=_("document_id del ReceivedDocument (vacio si fallo antes del despacho)"),
    )
    source = models.CharField(max_length=10, choices=Source.choices, default=Source.EMAIL)
    filename = models.CharField(max_length=255, blank=True, null=True, verbose_name=_("Archivo"))
    document_type = models.CharField(max_length=50, blank=True, null=True)
    handler = models.CharField(max_length=100, blank=True, null=True)
    domain = models.CharField(max_length=50, blank=True, null=True)
    status = models.CharField(max_length=20, choices=Status.choices, db_index=True)
    numero = models.CharField(max_length=100, blank=True, null=True)
    error_message = models.TextField(blank=True, null=True, verbose_name=_("Error"))

    class Meta(BaseModel.Meta):
        verbose_name = _("Procesamiento de documento")
        verbose_name_plural = _("Procesamientos de documento")
        indexes = [models.Index(fields=["run", "status"])]

    def __str__(self):
        return f"DocumentProcessing(run={self.run_id}, {self.filename}, status={self.status})"


class MailIngestionCandidate(BaseModel):
    """
    REGISTRO DURADERO de cada XML encontrado en el buzon (uno por huella SHA-256 del contenido).

    Es a la vez la bandeja (los pendientes) y la memoria de deduplicacion: lo importado, duplicado,
    rechazado o IGNORADO por el usuario sigue aqui y una busqueda futura (otro run, otro rango, otro
    correo, otro nombre de archivo) lo reconoce por su huella y NO lo vuelve a presentar como pendiente.
    `run` es el run que lo encontro primero; `last_seen_run`, el ultimo que lo volvio a ver.
    Nunca reemplaza a Factura: la idempotencia fiscal (CUFE/CUDE) sigue en guardar_desde_dto().
    La limpieza periodica solo purga el contenido (xml_text/dto) de lo ya resuelto: nunca borra la fila.
    """

    class Status(models.TextChoices):
        DETECTED = "DETECTED", "DETECTED"
        READY = "READY", "READY"
        ALREADY_IMPORTED = "ALREADY_IMPORTED", "ALREADY_IMPORTED"
        REQUIRES_REVIEW = "REQUIRES_REVIEW", "REQUIRES_REVIEW"
        PROCESSING = "PROCESSING", "PROCESSING"
        IMPORTED = "IMPORTED", "IMPORTED"
        DUPLICATE = "DUPLICATE", "DUPLICATE"
        REJECTED = "REJECTED", "REJECTED"
        FAILED = "FAILED", "FAILED"
        UNSUPPORTED_FORMAT = "UNSUPPORTED_FORMAT", "UNSUPPORTED_FORMAT"  # RAR/7z
        IGNORED = (
            "IGNORED",
            "IGNORED",
        )  # retirado de la bandeja por el usuario; la huella se conserva

    # Pendientes de accion del usuario (lo que muestra la bandeja). Lo demas esta resuelto.
    PENDIENTES = ("READY", "REQUIRES_REVIEW", "FAILED", "DETECTED")
    # Se pueden cargar a Facturas. REQUIRES_REVIEW (tercero o NIT ambiguo) tambien: cargarlo o retirarlo es
    # decision del usuario; si el documento no es de la empresa queda sin naturaleza ("Revisar").
    CARGABLES = ("READY", "REQUIRES_REVIEW", "FAILED", "DETECTED")

    uuid = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    run = models.ForeignKey(
        MailIngestionRun,
        on_delete=models.CASCADE,
        related_name="candidates",
        verbose_name=_("Ejecucion de busqueda"),
    )
    last_seen_run = models.ForeignKey(
        MailIngestionRun,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="seen_candidates",
        verbose_name=_("Ultima busqueda que lo vio"),
    )
    last_seen_at = models.DateTimeField(null=True, blank=True)
    message_uid = models.BigIntegerField(null=True, blank=True, db_index=True)
    message_id = models.CharField(
        max_length=255, null=True, blank=True
    )  # historico: aqui se guardaba el UID
    message_id_header = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text=_("Header Message-ID del correo (RFC 5322)."),
    )
    attachment_index = models.PositiveSmallIntegerField(
        null=True, blank=True, help_text=_("Posicion del adjunto dentro del correo (0 = primero).")
    )
    size_bytes = models.PositiveIntegerField(null=True, blank=True)
    received_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=_("Header Date del correo -- no confundir con fecha_emision del XML."),
    )
    asunto = models.CharField(max_length=500, blank=True, default="")
    remitente = models.CharField(max_length=255, blank=True, default="")
    source_filename = models.CharField(max_length=255, blank=True, default="")
    internal_filename = models.CharField(
        max_length=255,
        null=True,
        blank=True,
        help_text=_("Ruta dentro del comprimido, si aplica."),
    )
    xml_text = models.TextField(blank=True, default="")  # vacio si UNSUPPORTED_FORMAT
    dto = models.JSONField(
        default=dict,
        blank=True,
        encoder=DjangoJSONEncoder,  # el dto trae Decimal en los totales
        help_text=_("DTO ya parseado: evita re-parsear al importar."),
    )
    sha256 = models.CharField(
        max_length=64,
        help_text=_("Huella del contenido; unica: es la memoria de deduplicacion entre runs."),
    )
    numero = models.CharField(max_length=100, null=True, blank=True)
    fecha_emision = models.DateField(null=True, blank=True)
    emisor_nit = models.CharField(max_length=30, null=True, blank=True)
    emisor_razon_social = models.CharField(max_length=255, null=True, blank=True)
    receptor_nit = models.CharField(max_length=30, null=True, blank=True)
    receptor_razon_social = models.CharField(max_length=255, null=True, blank=True)
    total = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True)
    moneda = models.CharField(max_length=10, null=True, blank=True)
    cufe = models.CharField(max_length=255, null=True, blank=True, db_index=True)
    # Tri-estado (None = sin validar). Nombre heredado del CRM: lo lee facturas_main.js.
    belongs_to_tenant = models.BooleanField(null=True, verbose_name=_("Pertenece a la empresa"))
    validation_message = models.TextField(null=True, blank=True)
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.DETECTED, db_index=True
    )
    document_processing = models.ForeignKey(
        DocumentProcessing,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="candidates",
        help_text=_("Resultado final una vez importado."),
    )
    factura = models.ForeignKey(
        Factura,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="mail_candidates",
        help_text=_("Factura creada (o ya existente) a la que quedo vinculado este archivo."),
    )
    acted_by = models.ForeignKey(
        "perfil.Perfil",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="mail_candidate_actions",
        verbose_name=_("Ultima accion manual por"),
    )
    acted_at = models.DateTimeField(
        null=True, blank=True, verbose_name=_("Fecha de la accion manual")
    )

    class Meta(BaseModel.Meta):
        verbose_name = _("Candidato de ingesta por correo")
        verbose_name_plural = _("Candidatos de ingesta por correo")
        ordering = ("id",)
        constraints = [
            # Una sola fila por contenido: el mismo archivo en otro correo, otro run u otro nombre es el mismo registro.
            models.UniqueConstraint(fields=["sha256"], name="mail_candidato_sha_unico")
        ]
        indexes = [models.Index(fields=["run", "status"]), models.Index(fields=["status"])]

    def __str__(self):
        return (
            f"MailIngestionCandidate(run={self.run_id}, "
            f"{self.numero or self.source_filename}, status={self.status})"
        )


# ═══════════════════════════════════════════════════════════════════════════
# Conciliacion con fuentes DIAN (conector DIAN, Fase 2). SOLO LECTURA: compara un lote importado
# (FacturaImportBatch) con las facturas del ERP y deja el resultado; no crea ni cambia facturas,
# terceros ni asientos. Las propuestas de correccion (Fase 4) colgaran de las lineas.
# ═══════════════════════════════════════════════════════════════════════════
class ConciliacionDian(BaseModel):
    """Una ejecucion de conciliacion de un lote importado contra el ERP, con su alcance y sus conteos."""

    class Cobertura(models.TextChoices):
        PARCIAL = (
            "PARCIAL",
            _("Parcial: el archivo puede no traer todos los documentos del periodo"),
        )
        COMPLETA = "COMPLETA", _("Completa: el archivo trae todos los documentos del periodo")

    class Estado(models.TextChoices):
        COMPLETADA = "COMPLETADA", _("Completada")
        FALLIDA = "FALLIDA", _("Fallida")

    uuid = models.UUIDField(default=uuid.uuid4, editable=False, unique=True, db_index=True)
    batch = models.ForeignKey(
        FacturaImportBatch, on_delete=models.PROTECT, related_name="conciliaciones"
    )
    cobertura = models.CharField(
        max_length=10, choices=Cobertura.choices, default=Cobertura.PARCIAL
    )
    periodo_inicio = models.DateField(null=True, blank=True)
    periodo_fin = models.DateField(null=True, blank=True)
    estado = models.CharField(max_length=12, choices=Estado.choices, default=Estado.COMPLETADA)
    tolerancia_documento = models.DecimalField(max_digits=12, decimal_places=2)
    conteos = models.JSONField(default=dict, blank=True)
    avisos = models.JSONField(default=list, blank=True)
    creado_por = models.ForeignKey(
        "perfil.Perfil", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta(BaseModel.Meta):
        verbose_name = _("Conciliacion DIAN")
        verbose_name_plural = _("Conciliaciones DIAN")
        ordering = ("-created_at",)

    def __str__(self):
        return f"Conciliacion DIAN {self.uuid} ({self.estado})"


class ConciliacionDianLinea(BaseModel):
    """Resultado de comparar UN documento de la fuente (o UNA factura del ERP sin contraparte)."""

    class Estado(models.TextChoices):
        CONCILIADO = "CONCILIADO", _("Conciliado")
        POR_REVISAR = "POR_REVISAR", _("Por revisar")
        CONFLICTO = "CONFLICTO", _("Conflicto")
        SIN_COBERTURA = "SIN_COBERTURA", _("Sin cobertura")

    class Contabilidad(models.TextChoices):
        NO_APLICA = "NO_APLICA", _("No aplica")
        SIN_ASIENTO = "SIN_ASIENTO", _("Sin asiento")
        ASIENTO_BORRADOR = "ASIENTO_BORRADOR", _("Asiento en borrador")
        ASIENTO_APROBADO = "ASIENTO_APROBADO", _("Asiento aprobado")

    conciliacion = models.ForeignKey(
        ConciliacionDian, on_delete=models.CASCADE, related_name="lineas"
    )
    fila = models.ForeignKey(
        FacturaImportRow, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    factura = models.ForeignKey(
        Factura, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    regla = models.CharField(max_length=4, help_text=_("R1..R9 de DIAN_RECONCILIATION_RULES.md"))
    estado = models.CharField(max_length=14, choices=Estado.choices, db_index=True)
    naturaleza = models.CharField(max_length=10, blank=True, default="")
    identidad = models.CharField(max_length=120, blank=True, default="")
    valores_fuente = models.JSONField(default=dict, blank=True)
    valores_erp = models.JSONField(default=dict, blank=True)
    diferencias = models.JSONField(default=list, blank=True)
    contabilidad = models.CharField(
        max_length=20, choices=Contabilidad.choices, default=Contabilidad.NO_APLICA
    )
    mensaje = models.CharField(max_length=300, blank=True, default="")
    uuid = models.UUIDField(default=uuid.uuid4, editable=False, unique=True, db_index=True)

    class Meta(BaseModel.Meta):
        verbose_name = _("Linea de conciliacion DIAN")
        verbose_name_plural = _("Lineas de conciliacion DIAN")
        ordering = ("id",)
        indexes = [models.Index(fields=["conciliacion", "estado"])]


class PropuestaCorreccion(BaseModel):
    """
    Propuesta de correccion nacida de una linea de conciliacion DIAN (conector DIAN, Fase 4).

    SOLO registra y aprueba la decision: aprobar NO cambia ninguna factura, tercero ni asiento. Aplicarla es la
    Fase 5 (`APLICADA` queda reservado y hoy ningun servicio llega a el). `hash_documento` fija como estaba la factura
    al proponer para que la aplicacion detecte que cambio despues.
    """

    class Tipo(models.TextChoices):
        CARGAR_XML = "CARGAR_XML", _("Cargar el XML del documento que el ERP no tiene")
        CORREGIR_DATOS = "CORREGIR_DATOS", _("Corregir datos de la factura segun la DIAN")
        ACEPTAR_DIFERENCIA = "ACEPTAR_DIFERENCIA", _("Aceptar la diferencia sin cambios")

    class Estado(models.TextChoices):
        PENDIENTE = "PENDIENTE", _("Pendiente de aprobacion")
        APROBADA = "APROBADA", _("Aprobada")
        RECHAZADA = "RECHAZADA", _("Rechazada")
        CANCELADA = "CANCELADA", _("Cancelada")
        APLICADA = "APLICADA", _("Aplicada")  # reservado (Fase 5)

    uuid = models.UUIDField(default=uuid.uuid4, editable=False, unique=True, db_index=True)
    linea = models.ForeignKey(
        ConciliacionDianLinea, on_delete=models.PROTECT, related_name="propuestas"
    )
    tipo = models.CharField(max_length=20, choices=Tipo.choices)
    estado = models.CharField(
        max_length=12, choices=Estado.choices, default=Estado.PENDIENTE, db_index=True
    )
    motivo = models.TextField()
    valores_actuales = models.JSONField(default=dict, blank=True)
    valores_propuestos = models.JSONField(default=dict, blank=True)
    evidencia = models.JSONField(default=dict, blank=True)
    advertencias = models.JSONField(default=list, blank=True)
    hash_documento = models.CharField(max_length=64, blank=True, default="")
    creada_por = models.ForeignKey(
        "perfil.Perfil", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    resuelta_por = models.ForeignKey(
        "perfil.Perfil", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    resuelta_en = models.DateTimeField(null=True, blank=True)
    motivo_resolucion = models.TextField(blank=True, default="")
    resultado = models.JSONField(default=dict, blank=True)

    class Meta(BaseModel.Meta):
        verbose_name = _("Propuesta de correccion DIAN")
        verbose_name_plural = _("Propuestas de correccion DIAN")
        ordering = ("-created_at",)
        constraints = [
            # Una linea tiene a lo sumo UNA propuesta viva: la rechazada o cancelada deja proponer otra.
            models.UniqueConstraint(
                fields=["linea"],
                condition=models.Q(estado__in=["PENDIENTE", "APROBADA", "APLICADA"]),
                name="fact_propuesta_dian_una_viva_por_linea",
            )
        ]

    def __str__(self):
        return f"Propuesta {self.tipo} ({self.estado})"


class PropuestaCorreccionEvento(BaseModel):
    """Bitacora inmutable de una propuesta: quien hizo que y en que estado la dejo."""

    propuesta = models.ForeignKey(
        PropuestaCorreccion, on_delete=models.CASCADE, related_name="eventos"
    )
    actor = models.ForeignKey(
        "perfil.Perfil", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    accion = models.CharField(max_length=20)
    estado_anterior = models.CharField(max_length=12, blank=True, default="")
    estado_posterior = models.CharField(max_length=12)
    detalle = models.TextField(blank=True, default="")

    class Meta(BaseModel.Meta):
        verbose_name = _("Evento de propuesta DIAN")
        verbose_name_plural = _("Eventos de propuestas DIAN")
        ordering = ("id",)


class MailAttachmentRecord(BaseModel):
    """Inventario por archivo de la ingesta por correo (F1): UNA fila por adjunto -o por miembro de un comprimido-
    de cada correo y buzon, con lo que paso con el (`outcome`). Nada se descarta sin dejar rastro.

    Unica por (buzon, correo, adjunto, ruta dentro del comprimido): repetir un escaneo actualiza la fila en vez de
    duplicarla. `stored_path` apunta al original exportado a disco (relativo a PRIVATE_MEDIA_ROOT); los archivos se
    guardan por huella dentro de la carpeta de SU buzon, asi que el mismo contenido no se escribe dos veces ni se
    mezcla entre cuentas."""

    class Outcome(models.TextChoices):
        UBL = "UBL", _("Factura / nota extraida")
        XML_NO_FACTURA = "XML_NO_FACTURA", _("XML sin factura")
        XML_ILEGIBLE = "XML_ILEGIBLE", _("XML ilegible")
        PDF_SIN_PROCESAR = "PDF_SIN_PROCESAR", _("PDF registrado, sin clasificar")
        PDF_FACTURA = "PDF_FACTURA", _("PDF de factura o nota")
        PDF_OTRO = "PDF_OTRO", _("PDF que no es factura")
        PDF_ILEGIBLE = "PDF_ILEGIBLE", _("PDF sin texto legible")
        ARCHIVO_EXPANDIDO = "ARCHIVO_EXPANDIDO", _("Comprimido abierto")
        ARCHIVO_ANIDADO = "ARCHIVO_ANIDADO", _("Comprimido dentro de comprimido")
        FORMATO_NO_SOPORTADO = "FORMATO_NO_SOPORTADO", _("Formato no soportado")
        ARCHIVO_CORRUPTO = "ARCHIVO_CORRUPTO", _("Archivo corrupto")
        DEMASIADO_GRANDE = "DEMASIADO_GRANDE", _("Demasiado grande")
        IRRELEVANTE = "IRRELEVANTE", _("No es formato de factura")
        PARTE_OMITIDA = "PARTE_OMITIDA", _("Parte del correo omitida")
        MIEMBRO_OMITIDO = "MIEMBRO_OMITIDO", _("Miembro de comprimido omitido")
        ERROR = "ERROR", _("Error")

    uuid = models.UUIDField(default=uuid.uuid4, editable=False, unique=True, db_index=True)
    mailbox_config = models.ForeignKey(
        "empresa.MailInboxConfig", on_delete=models.CASCADE, related_name="attachment_records"
    )
    run = models.ForeignKey(
        MailIngestionRun,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="attachment_records",
        help_text=_("Ultima ejecucion que vio el archivo."),
    )
    candidate = models.ForeignKey(
        "MailIngestionCandidate",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="attachment_records",
    )
    message_uid = models.BigIntegerField(null=True, blank=True)
    message_id_header = models.CharField(max_length=255, blank=True, default="")
    received_at = models.DateTimeField(null=True, blank=True)
    asunto = models.CharField(max_length=500, blank=True, default="")
    remitente = models.CharField(max_length=255, blank=True, default="")
    attachment_index = models.IntegerField()
    member_path = models.CharField(max_length=500, blank=True, default="")
    filename = models.CharField(max_length=255, blank=True, default="")
    content_type = models.CharField(max_length=150, blank=True, default="")
    size_bytes = models.BigIntegerField(default=0)
    sha256 = models.CharField(max_length=64, blank=True, default="")
    outcome = models.CharField(max_length=25, choices=Outcome.choices, db_index=True)
    reason = models.CharField(max_length=300, blank=True, default="")
    documents_found = models.PositiveIntegerField(default=0)
    detected_type = models.CharField(
        max_length=20,
        blank=True,
        default="",
        help_text=_("PDF: FACTURA, NOTA_CREDITO, NOTA_DEBITO, OTRO o ILEGIBLE."),
    )
    detected_number = models.CharField(max_length=60, blank=True, default="")
    detected_cufe = models.CharField(max_length=120, blank=True, default="", db_index=True)
    stored_path = models.CharField(max_length=500, blank=True, default="")
    scan_version = models.PositiveSmallIntegerField(default=1)
    times_seen = models.PositiveIntegerField(default=1)

    class Meta(BaseModel.Meta):
        verbose_name = _("Archivo de correo")
        verbose_name_plural = _("Archivos de correo")
        ordering = ("-id",)
        constraints = [
            models.UniqueConstraint(
                fields=["mailbox_config", "message_uid", "attachment_index", "member_path"],
                name="uq_mail_attachment_record",
            )
        ]
        indexes = [
            models.Index(fields=["mailbox_config", "sha256"], name="mail_att_box_sha_idx"),
            models.Index(fields=["mailbox_config", "outcome"], name="mail_att_box_outcome_idx"),
        ]

    def __str__(self):
        return f"{self.filename or '(sin nombre)'} [{self.outcome}]"


class MailMessageScan(BaseModel):
    """Memoria de escaneo: UN correo por buzon ya revisado. Sirve para no volver a descargar lo que ya se escaneo
    completo (con la misma `scan_version` del motor) y como historial de lo que cada buzon ha recorrido. Un correo
    solo queda `complete` si todos sus archivos se registraron sin error y no se corto por el tope del lote."""

    uuid = models.UUIDField(default=uuid.uuid4, editable=False, unique=True, db_index=True)
    mailbox_config = models.ForeignKey(
        "empresa.MailInboxConfig", on_delete=models.CASCADE, related_name="message_scans"
    )
    message_uid = models.BigIntegerField()
    uid_validity = models.BigIntegerField(
        null=True, blank=True, help_text=_("UIDVALIDITY de la carpeta (reservado para F4).")
    )
    message_id_header = models.CharField(max_length=255, blank=True, default="")
    received_at = models.DateTimeField(null=True, blank=True)
    asunto = models.CharField(max_length=500, blank=True, default="")
    remitente = models.CharField(max_length=255, blank=True, default="")
    run = models.ForeignKey(
        MailIngestionRun,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="message_scans",
        help_text=_("Ultima ejecucion que escaneo el correo."),
    )
    complete = models.BooleanField(default=False, db_index=True)
    files_count = models.PositiveIntegerField(default=0)
    errors_count = models.PositiveIntegerField(default=0)
    scan_version = models.PositiveSmallIntegerField(default=1)
    scanned_at = models.DateTimeField(default=timezone.now)
    times_scanned = models.PositiveIntegerField(default=1)

    class Meta(BaseModel.Meta):
        verbose_name = _("Correo escaneado")
        verbose_name_plural = _("Correos escaneados")
        ordering = ("-scanned_at",)
        constraints = [
            models.UniqueConstraint(
                fields=["mailbox_config", "message_uid"], name="uq_mail_message_scan"
            )
        ]

    def __str__(self):
        return f"{self.mailbox_config_id}:{self.message_uid} ({'completo' if self.complete else 'parcial'})"


class FacturaRevisionManual(BaseModel):
    """
    Bandeja de REVISION MANUAL de Facturas (PLAN_ACCION_PARSEO, Fase 3): un XML cuya fecha de emision falta, es
    ilegible o imposible NO se guarda como Factura (la fecha es un dato fiscal que nunca se infiere); queda aqui,
    visible para el operador, con el XML original, su procedencia y el motivo. Solo se libera con una correccion
    SOPORTADA (fuente + referencia verificable + motivo), que queda en el historial junto al valor extraido.
    Mientras este PENDIENTE no existe Factura, Venta, CxP, Cartera ni asiento derivado de este documento.
    """

    class Origen(models.TextChoices):
        CARGA = "CARGA", _("Carga manual")
        CORREO = "CORREO", _("Buzon de correo")

    class Motivo(models.TextChoices):
        AUSENTE = "fecha_emision_ausente", _("Fecha de emision ausente")
        INVALIDA = "fecha_emision_invalida", _("Fecha de emision invalida o imposible")

    class Estado(models.TextChoices):
        PENDIENTE = "PENDIENTE", _("Pendiente de revision")
        CORREGIDA = "CORREGIDA", _("Corregida y cargada")
        DESCARTADA = "DESCARTADA", _("Descartada")

    uuid = models.UUIDField(default=uuid.uuid4, editable=False, unique=True, db_index=True)
    sha256 = models.CharField(max_length=64, unique=True)
    origen = models.CharField(max_length=10, choices=Origen.choices)
    nombre_archivo = models.CharField(max_length=255, blank=True, default="")
    procedencia = models.JSONField(default=dict, blank=True)
    motivo = models.CharField(max_length=30, choices=Motivo.choices)
    valor_extraido = models.CharField(max_length=120, blank=True, default="")
    numero = models.CharField(max_length=60, blank=True, default="")
    cufe = models.CharField(max_length=200, blank=True, default="")
    emisor_nit = models.CharField(max_length=30, blank=True, default="")
    xml_text = models.TextField()
    dto = models.JSONField(default=dict, blank=True)
    estado = models.CharField(
        max_length=12, choices=Estado.choices, default=Estado.PENDIENTE, db_index=True
    )
    intentos = models.PositiveIntegerField(default=1)
    fecha_confirmada = models.DateTimeField(null=True, blank=True)
    fuente_soporte = models.CharField(max_length=120, blank=True, default="")
    referencia_soporte = models.TextField(blank=True, default="")
    motivo_correccion = models.TextField(blank=True, default="")
    resuelto_por = models.ForeignKey(
        "perfil.Perfil",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="revisiones_factura",
    )
    resuelto_at = models.DateTimeField(null=True, blank=True)
    factura = models.ForeignKey(
        Factura, on_delete=models.SET_NULL, null=True, blank=True, related_name="revision_manual"
    )
    historial = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = _("Revision manual de factura")
        verbose_name_plural = _("Revisiones manuales de facturas")

    def __str__(self):
        return f"{self.numero or self.nombre_archivo} ({self.motivo}, {self.estado})"
