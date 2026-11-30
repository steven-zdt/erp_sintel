"""
Modelos de Cotizaciones v2.62.0 - SINTEL FSD
"""

import uuid

from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.core.models import BaseModel
from apps.cotizaciones.choices.ambito_plantilla import AMBITOS_PLANTILLA_COTIZACION


def _cotizacion_anexo_upload_path(instance, filename):
    return f"cotizaciones/anexos/{filename}"


# Aprobaciones y ordenes de compra de clientes: fuera de MEDIA_ROOT (nginx sirve /media/ sin
# autenticacion); se descargan solo por el endpoint autenticado.
soportes_aprobacion_storage = FileSystemStorage(location=str(settings.PRIVATE_MEDIA_ROOT))


def _soportes_aprobacion_storage() -> FileSystemStorage:
    """Callable para que la migracion no fije la ruta absoluta de PRIVATE_MEDIA_ROOT."""
    return soportes_aprobacion_storage


def _hoy():
    """Default explicito para Cotizacion.fecha_emision -- mismo fallback
    que CotizacionService._build_header_fields() ya usa cuando el payload
    no trae una fecha (ver models.py, hallazgo real auditoria REL
    Cotizaciones, 2026-08-26)."""
    return timezone.localdate()


class Producto(BaseModel):
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, db_index=True, editable=False)
    codigo = models.CharField(max_length=50, blank=True)
    nombre = models.CharField(max_length=255)
    marca = models.CharField(max_length=100, blank=True)
    referencia = models.CharField(max_length=100, blank=True)
    unidad = models.CharField(max_length=20, default="UND")
    precio_venta = models.DecimalField(max_digits=15, decimal_places=2)
    activo = models.BooleanField(default=True)

    class Meta(BaseModel.Meta):
        db_table = "cotizaciones_producto"
        constraints = [
            # Antes solo se validaba en ProductoBusinessService.registrar()
            # (query + ValueError, sin select_for_update) -- condicion de
            # carrera real entre el check y el create() (hallazgo real,
            # auditoria REL Cotizaciones FASE 2, 2026-08-26). codigo es
            # blank=True (no null) -- la condicion excluye vacios para no
            # romper productos sin codigo, mismo criterio que la validacion
            # de aplicacion existente (`if codigo:`).
            models.UniqueConstraint(
                fields=["codigo"],
                condition=models.Q(codigo__gt=""),
                name="uniq_producto_codigo",
            ),
        ]


class Servicio(BaseModel):
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, db_index=True, editable=False)
    nombre = models.CharField(max_length=255)
    precio_venta = models.DecimalField(max_digits=15, decimal_places=2)
    activo = models.BooleanField(default=True)

    class Meta(BaseModel.Meta):
        db_table = "cotizaciones_servicio"


class PlantillaCotizacion(BaseModel):
    """
    Plantilla de gobernanza de un tipo de cotizacion (`Cotizacion.tipo_cotizacion`: mixto,
    productos o servicios): que debe traer la cotizacion, IVA y AIU por defecto y sus topes, la
    utilidad permitida por item y lo que se exige para enviarla. Sus `parametros` (JSON, ver
    services/plantilla_parametros.py) se editan desde la UI sin tocar codigo.

    Una plantilla activa por ambito (GENERAL o un tipo). Duplicar crea una version nueva; cada
    cotizacion guarda una copia (`Cotizacion.plantilla_snapshot`), asi editarla no altera las ya
    creadas. Distinta del «perfil de configuracion» (`ConfiguracionCotizacion`), que solo lleva la
    numeracion y los dias de validez.
    """

    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False, db_index=True)
    nombre = models.CharField(max_length=120)
    version = models.PositiveIntegerField(default=1)
    descripcion = models.TextField(blank=True, default="")
    ambito = models.CharField(
        max_length=30, choices=AMBITOS_PLANTILLA_COTIZACION, default="GENERAL"
    )
    parametros = models.JSONField(default=dict)
    activa = models.BooleanField(default=False, db_index=True)
    vigente_desde = models.DateField(null=True, blank=True)

    class Meta(BaseModel.Meta):
        db_table = "cotizaciones_plantilla"
        verbose_name = _("Plantilla de cotizacion")
        verbose_name_plural = _("Plantillas de cotizacion")
        ordering = ["-activa", "nombre", "-version"]
        constraints = [
            models.UniqueConstraint(
                fields=["nombre", "version"], name="uniq_plantilla_cotizacion_nombre_version"
            ),
            models.UniqueConstraint(
                fields=["ambito"],
                condition=models.Q(activa=True),
                name="uniq_plantilla_cotizacion_activa_por_ambito",
            ),
        ]

    def __str__(self):
        return f"{self.nombre} v{self.version}"


class Cotizacion(BaseModel):
    class Estado(models.TextChoices):
        """COTIZACIONES-02: codigos internos estables. Antes (COTIZACIONES-01,
        mismo dia) eran BORRADOR/ENVIADA/ACEPTADA/CANCELADA -- renombrados a
        estos 5 (ACEPTADA->APROBADA, CANCELADA->RECHAZADA, + ARCHIVADA nuevo)
        por decision explicita de esta mision. Verificado antes del rename:
        0 filas reales en ACEPTADA/CANCELADA en los 3 tenants (home/admin/
        aipoc) -- renombrado sin riesgo de datos, migracion de datos incluida
        de todas formas por seguridad (0002_...py). El label (texto visible)
        es configurable via CotizacionEstadoConfig; el `value` de este enum
        (lo que se persiste en BD y lo que usa TRANSICIONES_VALIDAS) NO debe
        cambiar nunca sin una migracion de datos explicita."""

        BORRADOR = "BORRADOR", _("Borrador")
        ENVIADA = "ENVIADA", _("Enviada")
        APROBADA = "APROBADA", _("Aprobada")
        RECHAZADA = "RECHAZADA", _("Rechazada")
        ARCHIVADA = "ARCHIVADA", _("Archivada")

    uuid = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    numero_cotizacion = models.CharField(max_length=50)

    codigo_unico = models.CharField(
        max_length=100,
        unique=True,
        db_index=True,
        blank=True,
        null=True,
        verbose_name=_("Codigo Unico"),
        help_text=_(
            'Codigo unico generado automaticamente desde el perfil de configuracion (ej: "STS. 0422-2026")'
        ),
    )

    cliente = models.ForeignKey(
        "clientes.Cliente", on_delete=models.SET_NULL, null=True, blank=True
    )
    # Tercero NO registrado como cliente: la cotizacion se puede emitir a
    # alguien que aun no esta en el sistema. Convertir a venta/proyecto
    # exige registrarlo antes como Cliente.
    tercero_nombre = models.CharField(
        max_length=200, blank=True, default="", verbose_name=_("Tercero (nombre o razon social)")
    )
    tercero_documento = models.CharField(
        max_length=30, blank=True, default="", verbose_name=_("Tercero (NIT/Documento)")
    )
    tercero_email = models.EmailField(blank=True, default="", verbose_name=_("Tercero (correo)"))
    tercero_telefono = models.CharField(
        max_length=30, blank=True, default="", verbose_name=_("Tercero (telefono)")
    )

    configuracion = models.ForeignKey(
        "cotizaciones.ConfiguracionCotizacion",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="cotizaciones",
    )
    tipo_cotizacion = models.CharField(max_length=20, default="MIXTO")
    # Gobernanza: plantilla del tipo de cotizacion con la que nacio y copia congelada de sus reglas
    # (editar la plantilla no cambia las cotizaciones ya creadas). Nullable solo por el historico.
    plantilla = models.ForeignKey(
        "cotizaciones.PlantillaCotizacion",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="cotizaciones",
        verbose_name=_("Plantilla de gobernanza"),
    )
    plantilla_snapshot = models.JSONField(null=True, blank=True, editable=False)
    # NO auto_now_add: CotizacionService._build_header_fields() siempre
    # calcula y pasa fecha_emision explicitamente (payload o
    # timezone.localdate() por defecto) -- con auto_now_add=True, Django
    # ignoraba ese valor en el INSERT y usaba timezone.now() sin importar
    # lo que el service calculara (bug real encontrado en auditoria REL
    # Cotizaciones, FASE 0/6, 2026-08-26). default= (no auto_now_add) deja
    # el campo escribible explicitamente mientras conserva un valor
    # implicito para callers que no lo pasan (ORM directo, tests, etc.) --
    # mismo calculo de fallback que _build_header_fields() ya usaba.
    fecha_emision = models.DateField(default=_hoy)
    fecha_vencimiento = models.DateField()
    estado = models.CharField(max_length=20, choices=Estado.choices, default=Estado.BORRADOR)
    # La fecha en que el cliente aprobo (la escribe quien registra la aprobacion; no se infiere).
    fecha_aprobacion_cliente = models.DateField(
        null=True, blank=True, editable=False, verbose_name=_("Fecha de aprobacion del cliente")
    )

    # DNA Financiero
    # Modalidad AIU (2026-11-18): con AIU, A/I/U van sobre el neto de los items y el IVA solo sobre la
    # utilidad (services/totales.py). Explicito: sin el, los % AIU se ignoran aunque vengan cargados.
    aplica_aiu = models.BooleanField(default=False)
    # Sin uso desde el 2026-11-30: el PDF con AIU siempre discrimina A, I y U (columna historica).
    aiu_mostrar_desglose = models.BooleanField(default=False)
    porcentaje_aiu_admin = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    porcentaje_aiu_imprevistos = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    porcentaje_aiu_utilidad = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    iva_porcentaje = models.DecimalField(max_digits=5, decimal_places=2, default=19.00)
    total_con_impuestos = models.DecimalField(max_digits=15, decimal_places=2, default=0)

    # Tiempos del Proyecto (v2.62.0)
    dias_totales = models.PositiveIntegerField(default=1)
    dias_infraestructura = models.PositiveIntegerField(default=0)
    dias_instalacion = models.PositiveIntegerField(default=0)
    dias_configuracion = models.PositiveIntegerField(default=0)
    dias_pruebas = models.PositiveIntegerField(default=0)

    # Sede — vinculacion para indicadores y KPIs por sede (DT-SEDE-04)
    sede = models.ForeignKey(
        "empresa.Sede",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="cotizaciones",
        verbose_name=_("Sede"),
        help_text=_(
            "Sede de la empresa que emite la cotizacion. "
            "Opcional — si no se asigna aplica a toda la empresa."
        ),
        db_index=True,
    )

    @property
    def destinatario_nombre(self) -> str:
        """Nombre del destinatario: el cliente registrado o, si no hay, el tercero."""
        if self.cliente_id:
            return self.cliente.razon_social
        return self.tercero_nombre

    def __str__(self):
        return f"{self.numero_cotizacion} - {self.destinatario_nombre or 'Sin cliente'}"

    class Meta(BaseModel.Meta):
        db_table = "cotizaciones_documento"
        constraints = [
            models.UniqueConstraint(
                fields=["configuracion", "numero_cotizacion"],
                name="unique_numero_cotizacion_por_perfil",
            )
        ]


class CotizacionSoporteAprobacion(BaseModel):
    """Aprobacion escrita u orden de compra con la que el cliente acepto la cotizacion."""

    class Tipo(models.TextChoices):
        APROBACION_ESCRITA = "APROBACION_ESCRITA", _("Aprobación escrita")
        ORDEN_COMPRA = "ORDEN_COMPRA", _("Orden de compra del cliente")

    uuid = models.UUIDField(default=uuid.uuid4, unique=True, db_index=True, editable=False)
    cotizacion = models.ForeignKey(
        Cotizacion, related_name="soportes_aprobacion", on_delete=models.CASCADE
    )
    tipo = models.CharField(max_length=30, choices=Tipo.choices)
    referencia = models.CharField(
        max_length=100, blank=True, default="", verbose_name=_("Numero o referencia")
    )
    archivo = models.FileField(
        upload_to="cotizaciones/aprobaciones/%Y/%m/",
        storage=_soportes_aprobacion_storage,
        max_length=255,
    )
    nombre_original = models.CharField(max_length=255)
    subido_por = models.ForeignKey(
        "perfil.Perfil", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )

    class Meta(BaseModel.Meta):
        db_table = "cotizaciones_soporte_aprobacion"
        ordering = ["created_at"]


class CotizacionItem(BaseModel):
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, db_index=True, editable=False)

    class TipoItem(models.TextChoices):
        PRODUCTO = "PRODUCTO", _("Equipo")
        MATERIAL = "MATERIAL", _("Material")
        SERVICIO = "SERVICIO", _("Servicio")

    cotizacion = models.ForeignKey(Cotizacion, related_name="items", on_delete=models.CASCADE)
    tipo_item = models.CharField(max_length=20, choices=TipoItem.choices)

    producto = models.ForeignKey(Producto, on_delete=models.SET_NULL, null=True, blank=True)
    servicio = models.ForeignKey(Servicio, on_delete=models.SET_NULL, null=True, blank=True)

    descripcion = models.TextField(blank=True, null=True, default="")
    marca = models.CharField(max_length=100, blank=True)
    referencia = models.CharField(max_length=100, blank=True)
    unidad = models.CharField(max_length=20, default="UND")

    cantidad = models.DecimalField(max_digits=12, decimal_places=2, default=1)
    costo_unitario = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    porcentaje_utilidad = models.DecimalField(max_digits=5, decimal_places=2, default=0)

    precio_unitario_venta = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    subtotal_linea = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    orden = models.PositiveIntegerField(default=0)

    class Meta(BaseModel.Meta):
        db_table = "cotizaciones_item"
        ordering = ["orden"]


class CotizacionEstadoConfig(BaseModel):
    """COTIZACIONES-02 (Fase 02): presentacion configurable por estado.

    El codigo (`codigo`) es uno de los 5 valores de `Cotizacion.Estado` --
    estable, nunca editable por el usuario, es la llave real usada por
    `TRANSICIONES_VALIDAS` y todo el codigo de negocio. Lo unico
    configurable aqui es COMO se presenta ese estado en la UI (label/color/
    icono/orden/activo). Las transiciones permitidas NO son configurables
    por diseño: el mandato pide "codigos internos estables" y permitir que
    un usuario reconfigure libremente que transiciones son validas
    reintroduciria el mismo riesgo (estado editable sin control real) que
    esta mision cierra. Los permisos de quien puede aprobar/rechazar/
    archivar reutilizan el mecanismo YA EXISTENTE (IsAdminOrReadOnly,
    mismo patron que el resto del modulo) -- no se crea un RBAC nuevo.

    No se extendio `ConfiguracionCotizacion` (mandato: "si existe una
    estructura adecuada, extenderla") porque esa app es 1:N por empresa
    (multiples perfiles de numeracion pueden estar activos a la vez,
    ver `ConfiguracionCotizacionViewSet.activar`) mientras que la
    presentacion de un estado es conceptualmente 1:1 por empresa -- forzarlo
    dentro de un perfil de numeracion crearia ambiguedad real si 2 perfiles
    activos configuraran colores/labels distintos para el mismo estado.
    """

    uuid = models.UUIDField(default=uuid.uuid4, unique=True, db_index=True, editable=False)
    codigo = models.CharField(max_length=20, choices=Cotizacion.Estado.choices)
    label = models.CharField(max_length=50, blank=True)
    color = models.CharField(max_length=20, blank=True, default="secondary")
    icono = models.CharField(max_length=50, blank=True, default="")
    orden = models.PositiveIntegerField(default=0)
    activo = models.BooleanField(default=True)

    class Meta(BaseModel.Meta):
        db_table = "cotizaciones_estado_config"
        ordering = ["orden"]
        constraints = [
            models.UniqueConstraint(
                fields=["codigo"],
                name="uniq_cot_estado_config",
            ),
        ]

    def __str__(self):
        return f"{self.codigo} -> {self.label or self.get_codigo_display()}"


class CotizacionHistorialEstado(BaseModel):
    """COTIZACIONES-02 (Fase 03): historial append-only de transiciones.

    No existe infraestructura transversal reutilizable en el proyecto para
    esto (auditado explicitamente: sin resultados de HistorialEstado/
    AuditLog/django-simple-history con la forma necesaria -- el unico
    "audit" existente es un logger de texto plano por archivo en
    apps.public.tenants.audit, no consultable como tabla). Modelo nuevo,
    minimo, siguiendo el mismo patron BaseModel del resto del
    proyecto.

    Append-only por diseño: no se expone ningun update/delete en el Service
    Layer (solo `crear_entrada`), y no hay ninguna migracion ni endpoint que
    permita alterar una fila ya escrita.
    """

    uuid = models.UUIDField(default=uuid.uuid4, unique=True, db_index=True, editable=False)
    cotizacion = models.ForeignKey(
        Cotizacion,
        related_name="historial_estados",
        on_delete=models.CASCADE,
    )
    estado_anterior = models.CharField(max_length=20, blank=True, default="")
    estado_nuevo = models.CharField(max_length=20)
    usuario = models.ForeignKey(
        "perfil.Perfil",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    motivo = models.TextField(blank=True, default="")

    class Meta(BaseModel.Meta):
        db_table = "cotizaciones_historial_estado"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["cotizacion", "-created_at"]),
        ]

    def __str__(self):
        return f"{self.cotizacion_id}: {self.estado_anterior} -> {self.estado_nuevo}"
