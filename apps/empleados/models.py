"""
Modelos de empleados, contratos y nóminas.

WARNING: v2.40: Arquitectura Tabulator Factory - Modelos Anemic (solo datos).

Principios:
- Cero Signals: Toda la lógica está en la capa de servicios (services.py)
- Service Layer: Lógica de negocio en services.py (qs_empleados_list, gestionar_contrato_service, etc.)
- Annotations: Campos calculados (tiene_contrato_activo, tiene_nominas_registradas) en services.py
- LIST_FIELDS: Campos mínimos para Tabulator definidos en services.py

WARNING: FLUJO SECUENCIAL (Máquina de Estados):
1. Empleado (creación inicial)
2. Contrato (requiere Empleado, habilita botón "Registrar Nómina")
3. Devengo/Nómina (requiere Contrato ACTIVO, habilita botón "Historial")
"""

import datetime
import uuid
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from apps.core.models import BaseModel

from .choices import (
    AFP_CHOICES,
    ARL_CHOICES,
    EPS_CHOICES,
    MOTIVO_RETIRO_CHOICES,
    RIESGO_ARL_CHOICES,
)


class Empleado(BaseModel):
    """
    Modelo de empleado (v2.95: Flujo Secuencial).

    WARNING: ANEMIC MODEL: Solo define estructura de datos.
    - Lógica de negocio en services.py (qs_empleados_list, etc.)
    - Anotaciones para UI reactiva en services.py (tiene_contrato_activo, tiene_nominas_registradas)
    - LIST_FIELDS definido en services.py para optimización de queries

    """

    TIPO_DOC = [
        ("CC", "Cédula de Ciudadanía"),
        ("CE", "Cédula de Extranjería"),
        ("PA", "Pasaporte"),
        ("PPT", "PPT"),
    ]
    ESTADOS = [("ACTIVO", "Activo"), ("RETIRADO", "Retirado")]

    # UUID Lookup Field (AGENTS.md §14)
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, db_index=True, editable=False)

    # Identificación y Datos Personales
    tipo_documento = models.CharField(max_length=5, choices=TIPO_DOC)
    numero_documento = models.CharField(max_length=32, db_index=True)
    primer_nombre = models.CharField(max_length=80)
    segundo_nombre = models.CharField(max_length=80, blank=True)
    primer_apellido = models.CharField(max_length=80)
    segundo_apellido = models.CharField(max_length=80, blank=True)
    email = models.EmailField()
    telefono = models.CharField(max_length=32, blank=True)

    # Seguridad Social (Campos v2.95)
    eps = models.CharField(max_length=10, choices=EPS_CHOICES, verbose_name=_("EPS"))
    afp = models.CharField(max_length=10, choices=AFP_CHOICES, verbose_name=_("Fondo de Pensión"))
    arl = models.CharField(max_length=10, choices=ARL_CHOICES, verbose_name=_("ARL Contratada"))
    nivel_riesgo_arl = models.CharField(max_length=5, choices=RIESGO_ARL_CHOICES, default="I")

    # Foto de perfil
    foto = models.ImageField(
        _("Foto"),
        upload_to="empleados/fotos/",
        null=True,
        blank=True,
        help_text=_("Foto de perfil del empleado (opcional)"),
    )

    # Estado y fechas
    estado = models.CharField(max_length=12, choices=ESTADOS, default="ACTIVO")
    fecha_ingreso = models.DateField()
    fecha_retiro = models.DateField(null=True, blank=True)
    # mision auditoria nomina FASE 21/22 (2026-09-10): catalogo controlado de
    # causal de retiro -- requerido por EmpleadoBusinessService.retirar_empleado()
    # al transicionar ACTIVO->RETIRADO. Determina si aplica indemnizacion por
    # despido sin justa causa (CST art. 64).
    motivo_retiro = models.CharField(
        max_length=30,
        choices=MOTIVO_RETIRO_CHOICES,
        null=True,
        blank=True,
        verbose_name=_("Motivo de Retiro"),
    )

    # Sede y Area (FASE 1: Capa de Datos)
    sede = models.ForeignKey(
        "empresa.Sede",
        on_delete=models.SET_NULL,
        related_name="empleados",
        null=True,
        blank=True,
        verbose_name=_("Sede"),
    )
    area = models.ForeignKey(
        "empresa.Area",
        on_delete=models.SET_NULL,
        related_name="empleados",
        null=True,
        blank=True,
        verbose_name=_("Area"),
    )

    # Resolución DIAN para nómina electrónica (DSPNE)
    # SET_NULL para no bloquear eliminación de resoluciones históricas
    resolucion_dian = models.ForeignKey(
        "ResolucionDIAN",
        on_delete=models.SET_NULL,
        related_name="empleados_asignados",
        null=True,
        blank=True,
        verbose_name=_("Resolución DIAN Nómina Electrónica"),
        help_text=_(
            "Resolución DIAN asignada para generar documentos de nómina electrónica (DSPNE)."
        ),
    )

    class Meta:
        verbose_name = _("Empleado")
        verbose_name_plural = _("Empleados")
        constraints = [
            models.UniqueConstraint(
                fields=["tipo_documento", "numero_documento"],
                name="uniq_empleado_documento",
            )
        ]
        indexes = [
            models.Index(fields=["estado"]),
            models.Index(fields=["numero_documento"]),
        ]

    @property
    def nombre_completo(self) -> str:
        return f"{self.primer_nombre} {self.primer_apellido}"

    def __str__(self):
        return f"{self.nombre_completo} ({self.numero_documento})"


class Contrato(BaseModel):
    """
    Contrato de trabajo (v2.60: Máquina de Estados Estricta + SSoT).

    WARNING: FLUJO SECUENCIAL: Requiere Empleado, habilita creación de Nómina.
    WARNING: MÁQUINA DE ESTADOS: Solo UN contrato ACTIVO por empleado (garantizado en constraint).
    WARNING: VALIDACIÓN: Lógica de integridad en clean() (no es lógica de negocio).

    Estados:
    - ACTIVO: Contrato vigente, permite crear nóminas
    - INACTIVO: Contrato finalizado, no permite crear nóminas
    - HISTORICO: Contrato archivado (legacy)
    """

    TIPOS = [
        ("FIJO", "Término Fijo"),
        ("INDEF", "Indefinido"),
        ("OBRA", "Obra o Labor"),
        ("PRESTACION", "Prestación de Servicios"),
    ]
    ESTADOS = [("ACTIVO", "Activo"), ("INACTIVO", "Inactivo"), ("HISTORICO", "Histórico")]
    HORAS_SEMANALES_CHOICES = [
        (36, "36 h/semana"),
        (40, "40 h/semana"),
        (42, "42 h/semana — Estándar Colombia 2026 (Ley 2101/2021)"),
        (44, "44 h/semana"),
        (48, "48 h/semana"),
    ]

    # UUID Lookup Field (AGENTS.md §14)
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, db_index=True, editable=False)

    # WARNING: FK a Empleado (sin limit_choices_to para permitir contratos históricos)
    empleado = models.ForeignKey(Empleado, on_delete=models.CASCADE, related_name="contratos")

    # Tipo y fechas
    tipo = models.CharField(max_length=10, choices=TIPOS)
    fecha_inicio = models.DateField()
    fecha_fin = models.DateField(null=True, blank=True)

    # Plantilla de reglas normativas que gobierna este contrato (prestaciones, PILA, nomina DIAN).
    # Se asigna al crearlo (la vigente de su tipo, o la elegida) y se guarda una copia: editar la
    # plantilla despues no cambia contratos ya creados.
    plantilla = models.ForeignKey(
        "PlantillaLiquidacion",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="contratos",
    )
    plantilla_snapshot = models.JSONField(null=True, blank=True, editable=False)

    # Valores económicos (WARNING: v2.95: Todos los valores en COP - Pesos Colombianos)
    salario_mensual = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
        help_text="Salario mensual en COP (Pesos Colombianos)",
    )
    auxilio_transporte = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0,
        help_text="Auxilio de transporte mensual pactado en COP",
    )
    prestamos_empresa = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0,
        help_text="Préstamos o deudas que la empresa tiene con el empleado en COP (puede ser 0)",
    )

    # Jornada laboral (Ley 2101/2021 — reduccion progresiva, 42h en 2026)
    horas_semanales = models.PositiveSmallIntegerField(
        default=42,
        choices=HORAS_SEMANALES_CHOICES,
        help_text="Horas laborales semanales pactadas. Referencia para calculo de H.E. y recargos.",
    )

    # Información adicional
    cargo = models.CharField(max_length=120)
    archivo_pdf = models.FileField(
        upload_to="empleados/contratos/",
        null=True,
        blank=True,
        help_text="Copia digital del contrato firmado (PDF)",
    )

    # WARNING: MÁQUINA DE ESTADOS: estado es la fuente de verdad
    estado = models.CharField(
        max_length=12,
        choices=ESTADOS,
        default="ACTIVO",
        help_text="Estado del contrato: ACTIVO, INACTIVO o HISTORICO",
    )
    # WARNING: LEGACY: Campo activo se sincroniza con estado en save()
    activo = models.BooleanField(
        default=True, help_text="Campo legacy - usar estado='ACTIVO' en su lugar"
    )

    class Meta:
        verbose_name = _("Contrato")
        verbose_name_plural = _("Contratos")
        indexes = [
            models.Index(fields=["estado"]),
            models.Index(fields=["empleado", "estado"]),
            models.Index(fields=["empleado", "activo"]),
        ]
        constraints = [
            # WARNING: v2.60: Garantizar solo un contrato ACTIVO por empleado a nivel de DB
            models.UniqueConstraint(
                fields=["empleado"],
                condition=Q(estado="ACTIVO"),
                name="uniq_contrato_activo_per_empleado",
            )
        ]

    def clean(self):
        """Validación adicional para máquina de estados."""
        # Si el estado es NULL (datos existentes), establecer como INACTIVO
        if not self.estado:
            self.estado = "INACTIVO"
            self.activo = False

    def __str__(self):
        return f"Contrato {self.tipo} - {self.empleado.nombre_completo}"


class Devengo(BaseModel):
    """
    Nómina/Pago de nómina (v2.60: Inmutable, vinculado a Contrato ACTIVO + SSoT).

    WARNING: FLUJO SECUENCIAL: Requiere Contrato ACTIVO, habilita botón "Historial".
    WARNING: INMUTABLE: Una vez creada, solo se puede anular (no editar).
    WARNING: SSoT: neto_pagar se calcula en service layer como fuente de verdad.
    WARNING: PROPORCIONAL: Valores calculados según días_laborados (1-30).

    Cálculo:
    - Devengos = salario_base + auxilio_transporte + otros_devengos
    - Deducciones = salud_empleado + pension_empleado + prestamos + descuentos_operativos
    - neto_pagar = Devengos - Deducciones (calculado en service layer)
    """

    # UUID Lookup Field (AGENTS.md §14)
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, db_index=True, editable=False)

    # FKs
    empleado = models.ForeignKey(Empleado, on_delete=models.PROTECT, related_name="nominas")
    contrato = models.ForeignKey(Contrato, on_delete=models.PROTECT, related_name="pagos_nomina")

    # Periodo y fecha
    periodo_mes = models.CharField(max_length=7, help_text="Formato: YYYY-MM")
    fecha_inicio = models.DateField(
        null=True, blank=True, help_text="Primer dia del periodo laborado"
    )
    fecha_fin = models.DateField(null=True, blank=True, help_text="Ultimo dia del periodo laborado")
    fecha_pago = models.DateField()

    # WARNING: Días laborados para cálculo proporcional (0.5-30 días)
    # WARNING: v2.95: Permite decimales para soportar medio día (0.5) y cálculo por horas
    dias_laborados = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=30,
        validators=[MinValueValidator(Decimal("0.5"))],
        help_text="Días laborados en el periodo (0.5-30, permite decimales para medio día)",
    )

    # WARNING: DEVENGOS (valores proporcionales calculados en COP)
    salario_base = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        help_text="Salario base proporcional calculado en COP (según días laborados)",
    )
    auxilio_transporte = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0,
        help_text="Auxilio de transporte proporcional calculado en COP",
    )
    otros_devengos = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0,
        help_text="Otros devengos adicionales del periodo en COP (valor fijo, no proporcional)",
    )

    # Prima de servicios que se paga con esta nomina: la pone el boton «Calcular prima de servicios»
    # (LiquidacionPrestacion.devengo); no se digita. No es salario: no suma al IBC ni a los aportes.
    prima_servicios = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0,
        editable=False,
        help_text="Prima de servicios incluida en esta nomina (viene de su liquidacion de prima)",
    )
    # Lo demas que traen las liquidaciones enlazadas (cesantias, intereses, vacaciones, salario pendiente,
    # indemnizacion... ya NETO de sus descuentos): tampoco se digita, sube y baja con el enlace.
    liquidaciones_neto = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0,
        editable=False,
        help_text="Neto de las liquidaciones enlazadas distinto de la prima (cesantias, vacaciones...)",
    )

    # Horas extras y recargos (Decreto 2663/1950 - normativa vigente Colombia)
    horas_extras_diurnas = models.DecimalField(
        max_digits=6, decimal_places=2, default=0, help_text="H.E. diurnas Lun-Sab 6am-9pm (+25%)"
    )
    horas_extras_nocturnas = models.DecimalField(
        max_digits=6, decimal_places=2, default=0, help_text="H.E. nocturnas 9pm-6am (+75%)"
    )
    recargo_nocturno_horas = models.DecimalField(
        max_digits=6, decimal_places=2, default=0, help_text="Horas nocturnas ordinarias (+35%)"
    )
    recargo_festivo_horas = models.DecimalField(
        max_digits=6, decimal_places=2, default=0, help_text="Horas dominicales/festivas (+75%)"
    )
    valor_horas_extras = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0,
        editable=False,
        help_text="Valor calculado de H.E. y recargos en COP",
    )

    # WARNING: DEDUCCIONES (porcentajes legales + descuentos en COP)
    salud_empleado = models.DecimalField(
        max_digits=12, decimal_places=2, help_text="4% Ley - Deducción en COP"
    )
    pension_empleado = models.DecimalField(
        max_digits=12, decimal_places=2, help_text="4% Ley - Deducción en COP"
    )
    # otro descuento que se pueda agregar
    prestamos = models.DecimalField(
        max_digits=12, decimal_places=2, default=0, help_text="Préstamos descontados en COP"
    )
    prestamo_abonado = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0,
        editable=False,
        help_text="Parte de la cuota restada del saldo de préstamo del contrato",
    )
    descuentos_operativos = models.DecimalField(
        max_digits=12, decimal_places=2, default=0, help_text="Descuentos operativos varios en COP"
    )

    # Información adicional
    observaciones = models.TextField(blank=True, help_text="Observaciones sobre la nómina")

    # WARNING: SSoT: neto_pagar se calcula en service layer (en COP)
    neto_pagar = models.DecimalField(
        max_digits=12, decimal_places=2, editable=False, help_text="Neto a pagar en COP"
    )
    anulado = models.BooleanField(default=False, help_text="Nómina anulada (no se puede editar)")

    # WARNING: mision Access Context nomina 2026-08-21 -- FK opcional al periodo de
    # nomina que orquesto su creacion en lote (ver PeriodoNomina abajo). Nullable:
    # los Devengo historicos anteriores a esta migracion no pertenecen a ningun
    # periodo, y procesar_devengo() sigue funcionando igual sin periodo (creacion
    # individual). Devengo NO se convierte en periodo/lote -- sigue siendo la
    # entidad de calculo individual e inmutable; PeriodoNomina es el contenedor.
    periodo = models.ForeignKey(
        "PeriodoNomina",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="devengos",
        help_text="Periodo de nomina al que pertenece (nullable por compatibilidad historica)",
    )

    # DEUDA-31 (AUDITORIA_FLUJO_EMPLEADOS.md): aprobacion/pago INDIVIDUAL
    # por empleado dentro de un periodo -- hasta ahora solo existia a nivel
    # de PeriodoNomina completo (aprobar_periodo()/marcar_pagado() actuaban
    # siempre sobre todos los Devengo del periodo a la vez). Reutiliza el
    # motor generico de approvals (SolicitudAprobacion.TipoDocumento.
    # PAGO_NOMINA_INDIVIDUAL, objeto_uuid=Devengo.uuid) en vez de un ledger
    # nuevo -- mismo patron de campos denormalizados que ya usa
    # PeriodoNomina.aprobado_por/fecha_aprobacion/pagado_por/fecha_pago_real,
    # aqui a nivel de un Devengo individual. No reemplaza el estado del
    # periodo: un periodo PAGADO sigue siendo el registro manual sobre el
    # conjunto: estado_pago por Devengo es informacion mas fina dentro de
    # ese mismo periodo, no una maquina de estados paralela del periodo.
    ESTADOS_PAGO = [
        ("PENDIENTE", "Pendiente"),
        ("APROBADO", "Aprobado"),
        ("PAGADO", "Pagado"),
    ]
    estado_pago = models.CharField(
        max_length=20,
        choices=ESTADOS_PAGO,
        default="PENDIENTE",
        db_index=True,
        help_text="Aprobacion/pago individual de esta nomina (independiente del periodo)",
    )
    aprobado_por = models.ForeignKey(
        "perfil.Perfil",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="nominas_aprobadas",
        help_text="Quien aprobo esta nomina individual via Centro de Aprobaciones",
    )
    fecha_aprobacion = models.DateTimeField(null=True, blank=True)
    pagado_por = models.ForeignKey(
        "perfil.Perfil",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="nominas_pagadas",
        help_text="Quien registro el pago de esta nomina individual",
    )
    fecha_pago_real = models.DateField(
        null=True,
        blank=True,
        help_text="Fecha en que se marco como pagada esta nomina individual (registro manual)",
    )

    class Meta:
        verbose_name = _("Nómina")
        verbose_name_plural = _("Nóminas")
        indexes = [
            models.Index(fields=["fecha_pago"]),
            models.Index(fields=["empleado", "fecha_pago"]),
            models.Index(fields=["empleado", "anulado"]),
            models.Index(fields=["contrato"]),
            models.Index(fields=["periodo_mes"]),
        ]
        constraints = [
            # WARNING: v2.60: Nómina Multitanda - Permitir múltiples registros por mes
            # Unicidad basada en empleado + periodo_mes + fecha_pago (permite semanas/quincenas)
            models.UniqueConstraint(
                fields=["empleado", "periodo_mes", "fecha_pago"],
                condition=Q(anulado=False),
                name="uniq_nomina_per_empleado_periodo_fecha",
            ),
            # WARNING: mision PERIODOS-NOMINA-01 (2026-09-11): el constraint de
            # arriba es sobre el STRING periodo_mes; este es sobre la FK real a
            # PeriodoNomina (nullable por compatibilidad historica -- NULL no
            # colisiona consigo mismo en Postgres, asi que Devengo historicos
            # sin periodo no se ven afectados). Antes solo existia esta regla
            # a nivel de DevengoSerializer.validate() (api/serializers.py),
            # nunca a nivel de base de datos.
            models.UniqueConstraint(
                fields=["empleado", "periodo"],
                condition=Q(anulado=False),
                name="uniq_nomina_activo_per_empleado_periodo",
            ),
        ]

    def clean(self):
        # Validar que el contrato pertenezca al empleado y esté activo
        if self.contrato.empleado != self.empleado:
            raise ValidationError("El contrato seleccionado no pertenece al empleado.")
        # WARNING: v2.40: Máquina de Estados - Bloquear nómina si contrato no está ACTIVO
        if self.contrato.estado != "ACTIVO" and not self.pk:
            raise ValidationError("No se puede generar nómina: El contrato no está activo.")
        # Compatibilidad: también validar campo activo legacy
        if not self.contrato.activo and not self.pk:
            raise ValidationError("No se puede generar nómina para un contrato inactivo.")

    def __str__(self):
        return f"Nómina {self.periodo_mes} | {self.empleado.nombre_completo}"


class ResolucionDIAN(BaseModel):
    """
    Resolucion DIAN para Nomina Electronica.
    """

    uuid = models.UUIDField(default=uuid.uuid4, unique=True, db_index=True, editable=False)

    numero_resolucion = models.CharField(
        max_length=50, db_index=True, verbose_name="Numero Resolucion DIAN"
    )
    rango_desde = models.IntegerField(validators=[MinValueValidator(1)], verbose_name="Rango Desde")
    rango_hasta = models.IntegerField(validators=[MinValueValidator(1)], verbose_name="Rango Hasta")
    fecha_resolucion = models.DateField(
        verbose_name="Fecha de Emision", help_text="Fecha en la que la DIAN emitio la resolucion"
    )
    fecha_inicio = models.DateField(
        verbose_name="Fecha Inicio Aplicacion",
        help_text="Fecha desde la cual se empezara a usar en el sistema",
        default=datetime.date.today,
    )
    fecha_fin = models.DateField(
        verbose_name="Fecha Final Aplicacion", help_text="Fecha de vencimiento de la resolucion"
    )
    clave_tecnica = models.CharField(max_length=100, blank=True, null=True)
    vigente = models.BooleanField(
        default=True,
        db_index=True,
        verbose_name="Vigente (Prestablecida)",
        help_text="Solo una resolucion puede estar vigente para ser usada por defecto.",
    )
    prefijo = models.CharField(max_length=10, verbose_name="Prefijo")
    consecutivo = models.IntegerField(
        db_index=True,
        editable=False,
        verbose_name="Siguiente Consecutivo",
        default=1,
        help_text="Se inicializa automaticamente desde rango_desde al crear la resolucion.",
    )

    def formar_consecutivo(self, numero):
        """Une prefijo y numero para formar el identificador del documento."""
        return f"{self.prefijo}-{numero}"

    class Meta:
        verbose_name = "Resolucion DIAN"
        verbose_name_plural = "Resoluciones DIAN"
        ordering = ["-vigente", "-fecha_resolucion"]
        indexes = [
            models.Index(fields=["vigente"]),
        ]

    def save(self, *args, **kwargs):
        # Al crear, inicializar consecutivo en rango_desde para que los numeros
        # de documento queden dentro del rango autorizado por la DIAN.
        if not self.pk and (self.consecutivo is None or self.consecutivo < self.rango_desde):
            self.consecutivo = self.rango_desde
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.prefijo} {self.rango_desde}-{self.rango_hasta} (Vence: {self.fecha_fin})"

    def esta_dentro_de_fecha(self, fecha_referencia=None):
        if fecha_referencia is None:
            fecha_referencia = datetime.date.today()
        if isinstance(fecha_referencia, str):
            try:
                from django.utils.dateparse import parse_date

                parsed = parse_date(fecha_referencia)
                if parsed:
                    fecha_referencia = parsed
                else:
                    return False
            except Exception:
                return False
        return self.fecha_inicio <= fecha_referencia <= self.fecha_fin


class TransmisionNominaDIAN(BaseModel):
    """
    Transmision de Nomina Electronica a la DIAN.
    """

    ESTADOS = [
        ("PENDIENTE", "Pendiente"),
        ("ACEPTADO", "Aceptado"),
        ("RECHAZADO", "Rechazado"),
    ]

    uuid = models.UUIDField(default=uuid.uuid4, unique=True, db_index=True, editable=False)

    devengo = models.OneToOneField(Devengo, on_delete=models.CASCADE, related_name="transmision")
    resolucion = models.ForeignKey(
        ResolucionDIAN, on_delete=models.PROTECT, related_name="transmisiones"
    )

    numero_documento = models.CharField(max_length=64, db_index=True)
    cune = models.CharField(max_length=128, db_index=True, blank=True, null=True)
    estado_dian = models.CharField(max_length=20, choices=ESTADOS, default="PENDIENTE")

    xml_enviado = models.TextField(blank=True, null=True)
    xml_respuesta = models.TextField(blank=True, null=True)

    class Meta:
        verbose_name = "Transmision Nomina DIAN"
        verbose_name_plural = "Transmisiones Nomina DIAN"

    def __str__(self):
        return f"{self.numero_documento} ({self.get_estado_dian_display()})"


class PlantillaLiquidacion(BaseModel):
    """
    Plantilla normativa: porcentajes, bases y formulas con las que se calculan nomina,
    prestaciones e indemnizacion. Sus `parametros` (JSON, ver services/plantilla_parametros.py)
    se editan desde la UI cuando cambia la ley, sin tocar codigo.

    Una plantilla activa por ambito (GENERAL o un tipo de contrato). Duplicar crea una version
    nueva; las liquidaciones guardan una copia de la plantilla con la que se calcularon
    (`LiquidacionPrestacion.plantilla_snapshot`), asi editarla no altera el historico.
    """

    AMBITOS = [
        ("GENERAL", "General (todos los contratos)"),
        ("INDEF", "Contrato a término indefinido"),
        ("FIJO", "Contrato a término fijo"),
        ("OBRA", "Contrato de obra o labor"),
        ("PRESTACION", "Prestación de servicios"),
    ]

    uuid = models.UUIDField(default=uuid.uuid4, unique=True, db_index=True, editable=False)
    nombre = models.CharField(max_length=120)
    version = models.PositiveIntegerField(default=1)
    descripcion = models.TextField(blank=True, default="")
    ambito = models.CharField(max_length=12, choices=AMBITOS, default="GENERAL")
    parametros = models.JSONField(default=dict)
    activa = models.BooleanField(default=False, db_index=True)
    vigente_desde = models.DateField(null=True, blank=True)

    class Meta:
        verbose_name = "Plantilla de liquidacion"
        verbose_name_plural = "Plantillas de liquidacion"
        ordering = ["-activa", "nombre", "-version"]
        constraints = [
            models.UniqueConstraint(
                fields=["nombre", "version"], name="uniq_plantilla_nombre_version"
            ),
            models.UniqueConstraint(
                fields=["ambito"],
                condition=Q(activa=True),
                name="uniq_plantilla_activa_por_ambito",
            ),
        ]

    def __str__(self):
        return f"{self.nombre} v{self.version}"


class LiquidacionPrestacion(BaseModel):
    """
    Liquidacion de prestaciones sociales (Primas, Cesantias, Vacaciones, Liquidacion Definitiva).
    """

    TIPOS = [
        ("PRIMA_SERVICIOS", "Prima de Servicios"),
        ("CESANTIAS", "Cesantias"),
        ("VACACIONES", "Vacaciones"),
        ("LIQUIDACION_DEFINITIVA", "Liquidacion Definitiva"),
    ]
    ESTADOS = [
        ("PROYECTADO", "Proyectado"),
        ("PAGADO", "Pagado"),
    ]

    uuid = models.UUIDField(default=uuid.uuid4, unique=True, db_index=True, editable=False)

    empleado = models.ForeignKey(Empleado, on_delete=models.PROTECT, related_name="liquidaciones")
    contrato = models.ForeignKey(Contrato, on_delete=models.PROTECT, related_name="liquidaciones")

    tipo_liquidacion = models.CharField(max_length=30, choices=TIPOS)
    fecha_corte = models.DateField()
    dias_base_calculo = models.IntegerField()
    base_salarial = models.DecimalField(max_digits=14, decimal_places=2)
    valor_total = models.DecimalField(max_digits=14, decimal_places=2)
    estado = models.CharField(max_length=20, choices=ESTADOS, default="PROYECTADO")
    desglose_conceptos = models.JSONField(null=True, blank=True)
    observaciones = models.TextField(null=True, blank=True)

    # --- Hoja oficial "Liquidacion de contrato de trabajo" (formato SINTEL) ---
    # Las filas anteriores a la hoja quedan con estos campos vacios (su detalle sigue en desglose_conceptos).
    causa_liquidacion = models.CharField(max_length=120, blank=True, default="")
    cargo = models.CharField(max_length=120, blank=True, default="")
    fecha_inicio_contrato = models.DateField(null=True, blank=True)
    fecha_terminacion = models.DateField(null=True, blank=True)
    # Factores salariales
    sueldo_basico = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    auxilio_transporte = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    promedio_salario_variable = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    total_base_liquidacion = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    sanciones_dias = models.DecimalField(max_digits=7, decimal_places=2, default=0)
    # Tiempos
    tiempo_laborado_dias = models.PositiveIntegerField(default=0)
    fecha_corte_prima = models.DateField(null=True, blank=True)
    fecha_corte_cesantias = models.DateField(null=True, blank=True)
    fecha_corte_vacaciones = models.DateField(null=True, blank=True)
    dias_prima = models.PositiveIntegerField(default=0)
    dias_cesantias = models.PositiveIntegerField(default=0)
    dias_intereses = models.PositiveIntegerField(default=0)
    dias_vacaciones = models.PositiveIntegerField(default=0)
    dias_vacaciones_tomadas = models.DecimalField(max_digits=7, decimal_places=2, default=0)
    dias_vacaciones_pendientes = models.DecimalField(max_digits=7, decimal_places=2, default=0)
    # Conceptos
    valor_vacaciones = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    valor_cesantias = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    valor_intereses_cesantias = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    valor_prima = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    horas_extras_pendientes = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    dias_salario_pendientes = models.PositiveIntegerField(default=0)
    salario_pendiente = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    indemnizacion = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    # Deducciones
    base_deducciones = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    deduccion_salud = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    deduccion_pension = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    otras_deducciones = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    # Totales
    total_devengos = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    total_deducciones = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    valor_en_letras = models.CharField(max_length=300, blank=True, default="")
    elaborado_por = models.CharField(max_length=120, blank=True, default="")
    # Regla aplicada: la plantilla (si sigue existiendo) y una COPIA de sus parametros al calcular,
    # para que cambiar la ley despues no altere liquidaciones ya hechas. `pasos`: el desglose.
    plantilla = models.ForeignKey(
        PlantillaLiquidacion,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="liquidaciones",
    )
    plantilla_snapshot = models.JSONField(null=True, blank=True)
    # Nomina que paga esta liquidacion (cualquier tipo): su valor viaja en `Devengo.prima_servicios` (la prima)
    # y `Devengo.liquidaciones_neto` (el resto) y ese devengo es quien se contabiliza y se paga, asi que la
    # liquidacion enlazada no genera un asiento propio y su estado sigue al de la nomina.
    devengo = models.ForeignKey(
        Devengo,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="liquidaciones",
    )

    class Meta:
        verbose_name = "Liquidacion de Prestacion"
        verbose_name_plural = "Liquidaciones de Prestaciones"


class PeriodoNomina(BaseModel):
    """
    Periodo de nomina: agrupa los Devengo de todos los empleados de un mismo
    ciclo de pago y orquesta su flujo de aprobacion en lote.

    WARNING [mision nomina 2026-08-21, docs/nomina/NOMINA_BASELINE.md]: NO
    reemplaza a Devengo. Devengo sigue siendo la entidad de calculo
    individual, inmutable (update/partial_update -> 405). PeriodoNomina es
    el CONTENEDOR/PROCESO que orquesta la creacion en lote (llamando al
    mismo procesar_devengo() ya existente, una vez por empleado elegible) y
    el flujo de aprobacion sobre ese conjunto de Devengo -- nunca calcula ni
    persiste montos por si mismo.

    Maquina de estados (ver docs/nomina/NOMINA_FLUJO_EMPRESARIAL.md para el
    detalle completo de cada transicion):

        ABIERTO -> PRELIQUIDADO -> EN_REVISION -> APROBADO -> PAGADO -> CERRADO

    Excepciones: ANULADO (desde cualquier estado antes de PAGADO -- anula en
    cascada los Devengo del periodo), BLOQUEADO (pausa reversible, no
    transiciona automaticamente a ningun otro estado).

    WARNING: Pago -- no existe integracion real con Bancos para nomina hoy
    (ver NOMINA_BASELINE.md §2/§4). fecha_pago_real/pagado_por son un
    registro MANUAL minimo, no una integracion automatica -- documentado
    como gap conocido, no fabricado como si ya existiera.
    """

    ESTADOS = [
        ("ABIERTO", "Abierto"),
        ("PRELIQUIDADO", "Preliquidado"),
        ("EN_REVISION", "En revisión"),
        ("APROBADO", "Aprobado"),
        ("PAGADO", "Pagado"),
        ("CERRADO", "Cerrado"),
        ("ANULADO", "Anulado"),
        ("BLOQUEADO", "Bloqueado"),
    ]

    uuid = models.UUIDField(default=uuid.uuid4, unique=True, db_index=True, editable=False)

    periodo_mes = models.CharField(max_length=7, help_text="Formato: YYYY-MM")
    fecha_inicio = models.DateField()
    fecha_fin = models.DateField()
    fecha_pago = models.DateField(help_text="Fecha de pago planeada para el periodo")

    estado = models.CharField(max_length=20, choices=ESTADOS, default="ABIERTO", db_index=True)

    # WARNING: FK a perfil.Perfil (nunca directo al modelo de usuario global, AGENTS.md).
    # SET_NULL: conserva el registro historico del periodo aunque el perfil que
    # lo creo/aprobo/pago sea eliminado despues -- se pierde la atribucion
    # puntual, no el periodo en si (decision documentada, no verificada con
    # normativa contable real -- ver NOMINA_BASELINE.md bloqueador #2).
    creado_por = models.ForeignKey(
        "perfil.Perfil",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="periodos_nomina_creados",
    )
    aprobado_por = models.ForeignKey(
        "perfil.Perfil",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="periodos_nomina_aprobados",
    )
    fecha_aprobacion = models.DateTimeField(null=True, blank=True)

    fecha_pago_real = models.DateField(
        null=True, blank=True, help_text="Fecha en que se marcó como pagado (registro manual)"
    )
    pagado_por = models.ForeignKey(
        "perfil.Perfil",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="periodos_nomina_pagados",
    )

    observaciones = models.TextField(blank=True)

    class Meta:
        verbose_name = "Periodo de Nómina"
        verbose_name_plural = "Periodos de Nómina"
        indexes = [
            models.Index(fields=["estado"]),
            models.Index(fields=["periodo_mes"]),
        ]
        constraints = [
            # Un solo periodo "vivo" por mes y fecha de inicio (un periodo mensual o cada
            # quincena) -- permite recrearlo si el anterior fue ANULADO.
            models.UniqueConstraint(
                fields=["periodo_mes", "fecha_inicio"],
                condition=~Q(estado="ANULADO"),
                name="uniq_periodo_nomina_activo_mes",
            )
        ]

    @property
    def nombre(self) -> str:
        """G5-03: nombre que distingue la quincena ("2026-09 · 1ª quincena")."""
        import calendar

        ini, fin = self.fecha_inicio, self.fecha_fin
        if not ini or not fin:
            return self.periodo_mes
        ultimo = calendar.monthrange(ini.year, ini.month)[1]
        if ini.day == 1 and fin.day == ultimo and fin.month == ini.month:
            return f"{self.periodo_mes} · mes completo"
        if ini.day == 1 and fin.day == 15 and fin.month == ini.month:
            return f"{self.periodo_mes} · 1ª quincena"
        if ini.day == 16 and fin.month == ini.month:
            return f"{self.periodo_mes} · 2ª quincena"
        return f"{self.periodo_mes} · {ini:%d/%m} al {fin:%d/%m}"

    def __str__(self):
        return f"Período {self.periodo_mes} ({self.get_estado_display()})"


class EmpleadoImportBatch(BaseModel):
    """
    Expediente de UNA importacion de empleados desde Excel/CSV (alta masiva).

    PLAN_IMPORTAR_EXPORTAR_EMPLEADOS_EXCEL_CSV_LOOP.md (LOOP 1) -- mismo
    patron Batch+Row que `FacturaImportBatch`/`FacturaImportRow`
    (apps/facturas/models.py), simplificado: aqui no existe el
    concepto de "conciliar contra un documento existente", solo "crear o
    rechazar fila". Alcance confirmado por el usuario: solo alta del
    registro base Empleado, sin Contrato/Devengo/PeriodoNomina.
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
        help_text=_("Hash del archivo original, usado para idempotencia (igual que facturas)."),
    )
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.PREVIEW, verbose_name=_("Estado")
    )

    rows_total = models.PositiveIntegerField(default=0, verbose_name=_("Filas totales"))
    rows_valid = models.PositiveIntegerField(default=0, verbose_name=_("Filas válidas"))
    rows_invalid = models.PositiveIntegerField(default=0, verbose_name=_("Filas inválidas"))
    rows_created = models.PositiveIntegerField(default=0, verbose_name=_("Empleados creados"))
    rows_duplicate = models.PositiveIntegerField(default=0, verbose_name=_("Filas duplicadas"))

    created_by = models.ForeignKey(
        "perfil.Perfil",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="lotes_importacion_empleados",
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

    class Meta:
        verbose_name = _("Lote de Importación de Empleados")
        verbose_name_plural = _("Lotes de Importación de Empleados")
        db_table = "empleados_import_batch"
        indexes = [
            models.Index(fields=["status"], name="emp_imp_batch_status"),
        ]
        constraints = [
            # Dos cargas (concurrentes o no) del MISMO archivo
            # colapsan en 1 solo expediente -- mismo criterio que
            # FacturaImportBatch (LOOP 8 de esa mision).
            models.UniqueConstraint(fields=["sha256"], name="emp_imp_batch_unique_sha"),
        ]

    def __str__(self):
        return f"EmpleadoImportBatch({self.filename}, {self.status}, {self.rows_total} filas)"


class EmpleadoImportRow(BaseModel):
    """
    Una fila normalizada dentro de un EmpleadoImportBatch.

    Conserva raw_data (la fila tal cual vino del archivo) y
    normalized_data (ya en el formato que espera
    EmpleadoBusinessService.crear_empleado()) por separado, para auditoria
    -- mismo criterio que FacturaImportRow.
    """

    class Status(models.TextChoices):
        PENDING = "PENDING", _("Pendiente")
        VALID = "VALID", _("Válida")
        INVALID = "INVALID", _("Inválida")
        DUPLICATE_ROW = "DUPLICATE_ROW", _("Documento ya existe")
        CREATED = "CREATED", _("Empleado creado")
        FAILED = "FAILED", _("Error al procesar")

    uuid = models.UUIDField(
        default=uuid.uuid4,
        editable=False,
        unique=True,
        db_index=True,
        verbose_name=_("UUID"),
    )
    batch = models.ForeignKey(
        EmpleadoImportBatch,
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
        help_text=_("Payload listo para EmpleadoBusinessService.crear_empleado()."),
    )

    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.PENDING, verbose_name=_("Estado")
    )
    matched_empleado = models.ForeignKey(
        Empleado,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="filas_importacion",
        verbose_name=_("Empleado creado"),
        help_text=_("Solo se llena cuando status=CREATED."),
    )
    error_code = models.CharField(
        max_length=50, blank=True, default="", verbose_name=_("Código de error")
    )
    error_message = models.TextField(blank=True, default="", verbose_name=_("Mensaje de error"))

    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_("Fecha de creación"))

    class Meta:
        verbose_name = _("Fila de Importación de Empleados")
        verbose_name_plural = _("Filas de Importación de Empleados")
        db_table = "empleados_import_row"
        indexes = [
            models.Index(fields=["batch", "row_number"], name="emp_imp_row_batch_rownum"),
            models.Index(fields=["batch", "status"], name="emp_imp_row_batch_status"),
        ]
        ordering = ["batch", "row_number"]

    def __str__(self):
        return (
            f"EmpleadoImportRow(batch={self.batch_id}, row={self.row_number}, status={self.status})"
        )
