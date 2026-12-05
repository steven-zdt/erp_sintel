"""
Modelos de la empresa (single-tenant).

- Empresa: singleton (UniqueConstraint sobre singleton_key=1).
- Sede / Area: catalogos organizacionales simples (decision D2 del plan:
  sin alcance organizacional por usuario).

- MailInboxConfig: buzones de correo para la ingesta de facturas (Fase 6).
- CertificadoExistencia: certificado de existencia y representacion legal (Camara de Comercio), con su PDF.
- DeclaracionDian: declaracion/recibo presentado ante la DIAN (hoy F-2593 del Simple), con su PDF y su lectura.
"""

import uuid as uuid_module

from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.core.models import BaseModel, rut_storage


def _certificados_storage():
    """Storage privado (el mismo de los PDF del RUT): nunca MEDIA_ROOT, que se sirve sin autenticacion."""
    return rut_storage


def _ruta_certificado(instance, filename):
    return f"certificados_existencia/{instance.uuid}.pdf"


class Empresa(BaseModel):
    """Datos fiscales y de configuracion de la empresa (instancia unica)."""

    singleton_key = models.PositiveSmallIntegerField(
        default=1,
        editable=False,
        verbose_name=_("Clave Singleton"),
        help_text=_("Campo tecnico para garantizar una sola empresa (siempre 1)"),
    )

    razon_social = models.CharField(
        max_length=255, verbose_name=_("Razon Social"), help_text=_("Nombre legal de la empresa")
    )
    nit = models.CharField(
        max_length=20,
        unique=True,
        verbose_name=_("NIT"),
        help_text=_("Numero de Identificacion Tributaria (sin DV)"),
    )
    dv = models.CharField(
        max_length=2,
        blank=True,
        null=True,
        verbose_name=_("Digito de Verificacion"),
        help_text=_("Digito verificador del NIT"),
    )
    direccion = models.CharField(
        max_length=500, default="", blank=True, verbose_name=_("Direccion")
    )
    ciudad = models.CharField(max_length=100, default="", blank=True, verbose_name=_("Ciudad"))
    departamento = models.CharField(
        max_length=100, default="", blank=True, verbose_name=_("Departamento")
    )
    email = models.EmailField(default="", blank=True, verbose_name=_("Email"))
    activa = models.BooleanField(default=True, verbose_name=_("Activa"))
    telefono = models.CharField(max_length=20, default="", blank=True, verbose_name=_("Telefono"))
    email_contacto = models.EmailField(default="", blank=True, verbose_name=_("Email de Contacto"))
    owner_email = models.EmailField(
        default="",
        blank=True,
        db_index=True,
        verbose_name=_("Email del Propietario"),
        help_text=_("Email del administrador principal. No exponer en la UI."),
    )
    # Mismo vocabulario que Cliente y Proveedor (decision del usuario, 2026-10-24).
    REGIMEN = [
        ("ORDINARIO", "Régimen Ordinario"),
        ("SIMPLE", "Régimen Simple"),
        ("NO_RESP", "No responsable de IVA"),
    ]
    regimen_tributario = models.CharField(
        max_length=50,
        choices=REGIMEN,
        default="NO_RESP",
        blank=True,
        verbose_name=_("Regimen Tributario"),
    )
    moneda = models.CharField(
        max_length=8, default="COP", verbose_name=_("Moneda"), help_text=_("Codigo ISO 4217")
    )
    logo = models.ImageField(upload_to="logos/", blank=True, null=True, verbose_name=_("Logo"))
    website = models.URLField(blank=True, default="", verbose_name=_("Sitio Web"))

    # --- Datos del RUT (DIAN): mismas columnas que Cliente y Proveedor (PLAN_RUT_DIGEST.md) ---
    nombre_comercial = models.CharField(max_length=255, default="", blank=True)
    sigla = models.CharField(max_length=50, default="", blank=True)
    tipo_persona = models.CharField(max_length=10, default="JURIDICA", blank=True)
    pais = models.CharField(max_length=60, default="Colombia", blank=True)
    codigo_municipio = models.CharField(max_length=5, default="", blank=True)
    direccion_seccional = models.CharField(
        max_length=100, default="", blank=True, help_text=_("Direccion seccional de la DIAN")
    )
    fecha_inicio_actividad = models.DateField(null=True, blank=True)
    responsabilidades_rut = models.CharField(
        max_length=120,
        default="",
        blank=True,
        help_text=_("Codigos de responsabilidad del RUT, separados por coma"),
    )
    representante_legal_nombre = models.CharField(max_length=180, default="", blank=True)
    representante_legal_tipo_documento = models.CharField(max_length=5, default="", blank=True)
    representante_legal_documento = models.CharField(max_length=20, default="", blank=True)
    representante_legal_desde = models.DateField(null=True, blank=True)
    numero_formulario_rut = models.CharField(max_length=20, default="", blank=True)
    codigo_postal = models.CharField(max_length=10, default="", blank=True)
    telefono_alterno = models.CharField(max_length=20, default="", blank=True)
    ciiu_principal = models.CharField(max_length=4, default="", blank=True, db_index=True)
    ciiu_secundario = models.CharField(max_length=4, default="", blank=True)
    otras_actividades_ciiu = models.CharField(max_length=64, default="", blank=True)
    responsable_iva = models.BooleanField(default=False)
    gran_contribuyente = models.BooleanField(default=False)
    autoretenedor = models.BooleanField(default=False)
    es_retenedor = models.BooleanField(default=False, verbose_name=_("Es agente retenedor"))
    datos_rut = models.JSONField(
        null=True, blank=True, help_text=_("Resultado normalizado del RUT (esquema 1.0)")
    )
    rut_verificado_en = models.DateTimeField(
        null=True, blank=True, help_text=_("Cuando se cargo el RUT")
    )

    # --- Existencia y representacion legal (certificado de la Camara de Comercio) ---
    GRUPOS_NIIF = [
        ("GRUPO_1", _("Grupo 1 (NIIF plenas)")),
        ("GRUPO_2", _("Grupo 2 (NIIF para Pymes)")),
        ("GRUPO_3", _("Grupo 3 (microempresas)")),
    ]
    TAMANOS = [
        ("MICRO", _("Microempresa")),
        ("PEQUENA", _("Pequeña empresa")),
        ("MEDIANA", _("Mediana empresa")),
        ("GRANDE", _("Gran empresa")),
    ]
    grupo_niif = models.CharField(
        max_length=10,
        choices=GRUPOS_NIIF,
        default="",
        blank=True,
        help_text=_(
            "Marco contable (Decreto 2420 de 2015) segun el certificado de la Camara de Comercio"
        ),
    )
    tamano_empresarial = models.CharField(max_length=10, choices=TAMANOS, default="", blank=True)
    matricula_mercantil = models.CharField(max_length=20, default="", blank=True)
    fecha_matricula = models.DateField(null=True, blank=True)
    ultimo_anio_renovado = models.PositiveSmallIntegerField(null=True, blank=True)
    fecha_renovacion_matricula = models.DateField(null=True, blank=True)
    fecha_inscripcion_rit = models.DateField(
        null=True,
        blank=True,
        help_text=_("Inscripcion en el RIT (ICA Bogota) segun la Camara de Comercio"),
    )

    class Meta:
        verbose_name = _("Empresa")
        verbose_name_plural = _("Empresas")
        ordering = ["razon_social"]
        constraints = [
            models.UniqueConstraint(
                fields=["singleton_key"],
                name="unique_singleton_empresa",
                violation_error_message=_("Solo se permite una empresa."),
            )
        ]

    def __str__(self):
        return f"{self.razon_social} ({self.nit})"

    def clean(self):
        """Normaliza campos de texto antes de guardar."""
        for campo in (
            "nit",
            "razon_social",
            "direccion",
            "ciudad",
            "departamento",
            "telefono",
            "website",
        ):
            valor = getattr(self, campo)
            if valor:
                setattr(self, campo, str(valor).strip())
        if self.dv:
            self.dv = str(self.dv).strip()[:2]
        for campo in ("email", "email_contacto", "owner_email"):
            valor = getattr(self, campo)
            if valor:
                setattr(self, campo, valor.lower().strip())

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    @classmethod
    def get_solo(cls):
        """Retorna la instancia unica o None si aun no se configuro."""
        return cls.objects.filter(singleton_key=1).first()


class Sede(BaseModel):
    """Sedes o sucursales de la empresa."""

    uuid = models.UUIDField(default=uuid_module.uuid4, unique=True, editable=False)
    nombre = models.CharField(max_length=150, unique=True, verbose_name=_("Nombre"))
    direccion = models.CharField(
        max_length=255, verbose_name=_("Direccion"), blank=True, default=""
    )
    telefono = models.CharField(max_length=50, verbose_name=_("Telefono"), blank=True, default="")
    encargado_nombre = models.CharField(
        max_length=150, verbose_name=_("Nombre del Encargado"), blank=True, default=""
    )
    # FUENTE DE VERDAD UNICA de municipios (decision del usuario 2026-12-05): todo municipio del sistema
    # (p. ej. Factura.municipio_prestacion y el ICA del F-2593) se valida siempre contra los de las sedes.
    codigo_municipio = models.CharField(
        max_length=5,
        blank=True,
        default="",
        verbose_name=_("Municipio (codigo DANE)"),
        help_text=_("Codigo DANE/DIVIPOLA de 5 digitos, p. ej. 11001 Bogota, 25175 Chia."),
    )
    municipio = models.CharField(
        max_length=100, blank=True, default="", verbose_name=_("Municipio")
    )

    class Meta:
        verbose_name = _("Sede")
        verbose_name_plural = _("Sedes")
        ordering = ["nombre"]

    def __str__(self):
        return f"{self.nombre}"


class Area(BaseModel):
    """Areas o departamentos operativos dentro de una Sede."""

    uuid = models.UUIDField(default=uuid_module.uuid4, unique=True, editable=False)
    sede = models.ForeignKey(
        Sede,
        on_delete=models.CASCADE,
        related_name="areas",
        verbose_name=_("Sede"),
        help_text=_("Sede a la que pertenece esta area"),
    )
    nombre = models.CharField(max_length=150, verbose_name=_("Nombre"))
    codigo_funcionamiento = models.CharField(
        max_length=50,
        verbose_name=_("Codigo de Funcionamiento"),
        help_text=_("Codigo unico identificador del area dentro de la sede"),
    )

    class Meta:
        verbose_name = _("Area")
        verbose_name_plural = _("Areas")
        ordering = ["nombre"]
        indexes = [
            models.Index(fields=["nombre"]),
            models.Index(fields=["codigo_funcionamiento"]),
        ]
        constraints = [
            models.UniqueConstraint(fields=["sede", "nombre"], name="unique_area_nombre_per_sede"),
            models.UniqueConstraint(
                fields=["sede", "codigo_funcionamiento"], name="unique_area_codigo_per_sede"
            ),
        ]

    def __str__(self):
        return f"{self.nombre} ({self.sede.nombre})"


class MailInboxConfig(BaseModel):
    """
    Buzon de correo para la ingesta de facturas (Fase 6).

    Las contrasenas se guardan cifradas con Fernet (services/security/crypto.py):
    las cifra MailInboxConfigService y solo las descifra mailbox_provider, el
    unico punto desde donde maildigester obtiene credenciales.

    Sin los campos "legacy" del CRM (host, port, ssl, username, password,
    mailbox, ...): BD nueva, solo imap_* y smtp_*.
    """

    PROVIDER_CUSTOM = "custom"
    PROVIDER_GMAIL = "gmail"
    PROVIDER_CHOICES = (
        (PROVIDER_CUSTOM, _("Personalizado")),
        (PROVIDER_GMAIL, _("Gmail")),
    )

    uuid = models.UUIDField(default=uuid_module.uuid4, unique=True, editable=False)
    nombre = models.CharField(
        max_length=100,
        verbose_name=_("Nombre"),
        help_text=_("Alias legible para identificar esta configuracion"),
    )
    email_address = models.EmailField(
        blank=True,
        null=True,
        verbose_name=_("Email principal"),
        help_text=_("Direccion principal (usuario IMAP/SMTP por defecto)"),
    )
    provider = models.CharField(
        max_length=16,
        choices=PROVIDER_CHOICES,
        default=PROVIDER_CUSTOM,
        verbose_name=_("Proveedor"),
        help_text=_("Gmail fuerza imap.gmail.com:993 SSL; Personalizado usa los campos IMAP"),
    )

    # IMAP (recepcion)
    imap_host = models.CharField(max_length=255, default="imap.gmail.com", blank=True)
    imap_port = models.PositiveIntegerField(default=993, blank=True, null=True)
    imap_ssl = models.BooleanField(default=True, help_text=_("SSL/TLS implicito (puerto 993)"))
    imap_starttls = models.BooleanField(
        default=False, help_text=_("STARTTLS en lugar de SSL implicito (puerto 143)")
    )
    imap_username = models.CharField(
        max_length=255, blank=True, help_text=_("Por defecto: email_address")
    )
    # Token Fernet: ~1.4x la contrasena + ~100 caracteres.
    imap_password = models.CharField(
        max_length=512,
        blank=True,
        help_text=_("Cifrada. Gmail con 2FA requiere App Password"),
    )
    imap_mailbox = models.CharField(max_length=120, default="INBOX", blank=True)
    imap_mark_as_seen = models.BooleanField(
        default=False,
        help_text=_(
            "Marcar mensajes como leidos tras procesarlos. Por defecto NO: el buzon solo se lee, "
            "sin marcar ni mover correos, salvo que se active expresamente."
        ),
    )
    imap_move_processed_to = models.CharField(
        max_length=120,
        blank=True,
        null=True,
        help_text=_("Carpeta destino para mensajes procesados (opcional)"),
    )
    imap_max_attachment_mb = models.PositiveIntegerField(
        default=50, blank=True, null=True, help_text=_("Limite de adjuntos en MB (1-50)")
    )

    # SMTP (envio; opcional)
    smtp_host = models.CharField(max_length=255, default="smtp.gmail.com", blank=True, null=True)
    smtp_port = models.PositiveIntegerField(default=587, blank=True, null=True)
    smtp_ssl = models.BooleanField(default=False, help_text=_("SSL implicito (puerto 465)"))
    smtp_starttls = models.BooleanField(default=True, help_text=_("STARTTLS (puerto 587)"))
    smtp_username = models.CharField(
        max_length=255, blank=True, null=True, help_text=_("Por defecto: email_address")
    )
    smtp_password = models.CharField(
        max_length=512,
        blank=True,
        null=True,
        help_text=_("Cifrada. Por defecto se usa la contrasena IMAP"),
    )

    is_active = models.BooleanField(default=True, verbose_name=_("Activa"))

    class Meta:
        verbose_name = _("Configuracion de buzon de correo")
        verbose_name_plural = _("Configuraciones de buzones de correo")
        ordering = ("-updated_at",)
        indexes = [
            models.Index(fields=["provider"]),
            models.Index(fields=["email_address"]),
            models.Index(fields=["is_active"]),
        ]

    def __str__(self):
        if self.provider == self.PROVIDER_GMAIL:
            return f"{self.nombre} (Gmail: {self.email_address or self.imap_username})"
        return f"{self.nombre} ({self.imap_username}@{self.imap_host}:{self.imap_port})"


class CertificadoExistencia(BaseModel):
    """Certificado de Existencia y Representacion Legal de la Camara de Comercio, una fila por documento.

    El PDF se guarda en storage privado y `datos` conserva la lectura completa (esquema de
    `services.camara_comercio.leer_certificado`). Los certificados no se borran: son el rastro para soporte y
    auditoria; el vigente es el de fecha de expedicion mas reciente. `aplicado_en` marca cuando sus datos se
    copiaron a la Empresa (grupo NIIF, matricula, representante legal...).
    """

    uuid = models.UUIDField(default=uuid_module.uuid4, unique=True, editable=False)
    empresa = models.ForeignKey(
        Empresa, on_delete=models.CASCADE, related_name="certificados_existencia"
    )
    archivo = models.FileField(
        storage=_certificados_storage, upload_to=_ruta_certificado, max_length=200
    )
    nombre_original = models.CharField(max_length=255, blank=True, default="")
    sha256 = models.CharField(max_length=64, db_index=True)
    tamano = models.PositiveIntegerField(default=0)
    subido_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    fecha_expedicion = models.DateField(db_index=True)
    codigo_verificacion = models.CharField(max_length=40, blank=True, default="")
    camara = models.CharField(max_length=100, blank=True, default="")
    grupo_niif = models.CharField(max_length=10, blank=True, default="")
    representante_legal_nombre = models.CharField(max_length=180, blank=True, default="")
    representante_legal_documento = models.CharField(max_length=20, blank=True, default="")
    datos = models.JSONField(help_text=_("Lectura completa del certificado"))
    advertencias = models.JSONField(default=list, blank=True)
    aplicado_en = models.DateTimeField(null=True, blank=True)

    class Meta(BaseModel.Meta):
        verbose_name = _("Certificado de existencia y representacion legal")
        verbose_name_plural = _("Certificados de existencia y representacion legal")
        ordering = ["-fecha_expedicion", "-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["empresa", "sha256"], name="unique_certificado_existencia_sha256"
            ),
        ]

    def __str__(self):
        return f"Certificado {self.fecha_expedicion} ({self.codigo_verificacion})"


def _ruta_declaracion(instance, filename):
    return f"declaraciones_dian/{instance.uuid}.pdf"


class DeclaracionDian(BaseModel):
    """Declaracion o recibo presentado ante la DIAN, descargado del portal (hoy el F-2593 del Regimen Simple).

    El PDF se guarda en storage privado y `valores` conserva la lectura (cadenas decimales). No se editan ni se
    borran: son el rastro de lo presentado. Una correccion es otro formulario del mismo periodo (otro numero);
    la vigente es la de `fecha_pago` mas reciente.
    """

    FORMULARIO_F2593 = "F-2593"
    FORMULARIO_CHOICES = [(FORMULARIO_F2593, _("F-2593 Anticipo bimestral del Regimen Simple"))]

    uuid = models.UUIDField(default=uuid_module.uuid4, unique=True, editable=False)
    empresa = models.ForeignKey(
        Empresa, on_delete=models.CASCADE, related_name="declaraciones_dian"
    )
    formulario = models.CharField(max_length=10, choices=FORMULARIO_CHOICES, db_index=True)
    anio = models.PositiveSmallIntegerField(db_index=True)
    periodo = models.PositiveSmallIntegerField(help_text=_("Bimestre (1 a 6) para el F-2593"))
    numero_formulario = models.CharField(max_length=20)
    recibo_490 = models.CharField(max_length=20, blank=True, default="")
    fecha_pago = models.DateField(null=True, blank=True)
    tarifa = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        help_text=_("Tarifa SIMPLE consolidada (%)"),
    )
    ingresos_brutos = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    anticipo_simple = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    iva_generado = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    iva_descontable = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    valores = models.JSONField(help_text=_("Casillas leidas del formulario"))
    detalle = models.JSONField(default=dict, blank=True, help_text=_("ICA y filas sin nombre"))
    advertencias = models.JSONField(default=list, blank=True)
    archivo = models.FileField(
        storage=_certificados_storage, upload_to=_ruta_declaracion, max_length=200
    )
    nombre_original = models.CharField(max_length=255, blank=True, default="")
    sha256 = models.CharField(max_length=64, db_index=True)
    tamano = models.PositiveIntegerField(default=0)
    subido_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta(BaseModel.Meta):
        verbose_name = _("Declaracion DIAN")
        verbose_name_plural = _("Declaraciones DIAN")
        ordering = ["-anio", "-periodo", "-fecha_pago", "-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["empresa", "sha256"], name="unique_declaracion_dian_sha256"
            ),
            models.UniqueConstraint(
                fields=["empresa", "formulario", "numero_formulario"],
                name="unique_declaracion_dian_numero",
            ),
        ]

    def __str__(self):
        return f"{self.formulario} {self.anio}-P{self.periodo} ({self.numero_formulario})"


class DatoContadorF2593(BaseModel):
    """Datos que el ERP no puede deducir para el borrador del F-2593 de un bimestre, con su fuente (2026-11-20).

    - `aportes_pension`: casilla 45, aportes a pension A CARGO DEL EMPLEADOR pagados en el bimestre segun la PILA
      (la nomina del ERP no sabe quien cotiza).
    - `tarifas_ica`: {codigo DANE del municipio: tarifa consolidada por mil} para la hoja 2 (la que MUISCA trae o
      la que informa el contribuyente). Bogota se toma de la tarifa del ano si no se informa.
    El borrador los usa cuando no llegan como parametro; nunca se rellenan solos.
    """

    uuid = models.UUIDField(default=uuid_module.uuid4, unique=True, editable=False)
    empresa = models.ForeignKey(Empresa, on_delete=models.CASCADE, related_name="datos_f2593")
    anio = models.PositiveSmallIntegerField()
    periodo = models.PositiveSmallIntegerField(help_text=_("Bimestre (1 a 6)"))
    aportes_pension = models.DecimalField(max_digits=16, decimal_places=2, null=True, blank=True)
    tarifas_ica = models.JSONField(default=dict, blank=True)
    fuente = models.CharField(max_length=200)
    nota = models.TextField(blank=True, default="")

    class Meta(BaseModel.Meta):
        verbose_name = _("Dato del contador para el F-2593")
        verbose_name_plural = _("Datos del contador para el F-2593")
        constraints = [
            models.UniqueConstraint(
                fields=["empresa", "anio", "periodo"], name="unique_dato_contador_f2593"
            )
        ]

    def __str__(self):
        return f"F-2593 {self.anio}-B{self.periodo}: datos del contador"


class ObligacionDian(BaseModel):
    """Estado de una obligacion de la empresa ante la DIAN segun MUISCA «Consulta Obligacion Financiera» (2026-11-21).

    Es una COPIA de lo que dice el portal en la fecha `consultado_en`, no un calculo del ERP: se sincroniza leyendo el
    portal (ver `ObligacionesDianService.sincronizar`). `vigente=False` = no aparecio en la ultima consulta. Los
    saldos de deuda vencida no incluyen intereses ni sanciones (asi lo advierte MUISCA).
    """

    class EstadoSaldo(models.TextChoices):
        DEUDA_VENCIDA = "DEUDA_VENCIDA", _("Deuda vencida")
        AL_DIA = "AL_DIA", _("Al día")
        CON_EXCEDENTE = "CON_EXCEDENTE", _("Con excedente")
        SALDO_A_FAVOR = "SALDO_A_FAVOR", _("Saldo a favor")

    uuid = models.UUIDField(default=uuid_module.uuid4, unique=True, editable=False)
    empresa = models.ForeignKey(Empresa, on_delete=models.CASCADE, related_name="obligaciones_dian")
    obligacion = models.CharField(
        max_length=30, unique=True, help_text=_("Numero de obligacion en MUISCA")
    )
    impuesto = models.CharField(max_length=150)
    anio = models.PositiveSmallIntegerField()
    periodo = models.PositiveSmallIntegerField()
    estado_saldo = models.CharField(max_length=15, choices=EstadoSaldo.choices)
    valor = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    vigente = models.BooleanField(default=True)
    consultado_en = models.DateTimeField()
    fuente = models.CharField(max_length=250)

    class Meta(BaseModel.Meta):
        verbose_name = _("Obligacion DIAN (MUISCA)")
        verbose_name_plural = _("Obligaciones DIAN (MUISCA)")
        ordering = ("-anio", "-periodo")

    def __str__(self):
        return f"{self.obligacion} {self.impuesto} {self.anio}-{self.periodo}: {self.estado_saldo}"


class SincronizacionObligacionesDian(BaseModel):
    """Bitacora de cada lectura de «Consulta Obligacion Financiera» cargada en el ERP (totales por estado)."""

    uuid = models.UUIDField(default=uuid_module.uuid4, unique=True, editable=False)
    consultado_en = models.DateTimeField()
    fuente = models.CharField(max_length=250)
    nota = models.TextField(blank=True, default="")
    resumen = models.JSONField(default=dict, blank=True)
    registrado_por = models.ForeignKey(
        "perfil.Perfil", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta(BaseModel.Meta):
        verbose_name = _("Sincronizacion de obligaciones DIAN")
        verbose_name_plural = _("Sincronizaciones de obligaciones DIAN")
        ordering = ("-consultado_en",)

    def __str__(self):
        return f"Obligaciones DIAN al {self.consultado_en:%Y-%m-%d %H:%M}"
