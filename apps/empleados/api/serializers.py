"""
Serializers para Empleados v2.60.

WARNING: SINTEL v2.60: Sincronizacion Arquitectonica
- NormalizationMixin: Todos los serializadores heredan de este Mixin para sanitizar strings y validar tipos
- Validacion Estricta: validate_<field> para asegurar que las ForeignKeys sean validas
- Separacion List/Detail: ListSerializer para tablas, DetailSerializer para formularios
- Campos Explicitos: PROHIBIDO __all__, usar campos explicitos alineados con LIST_FIELDS y DETAIL_FIELDS
"""

import re
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import EmailValidator
from drf_spectacular.utils import extend_schema_field, inline_serializer
from rest_framework import serializers

from apps.core.api.permissions import get_rol
from apps.core.api.utils import NormalizationMixin as BaseMixin
from apps.empleados.models import (
    Contrato,
    Devengo,
    Empleado,
    EmpleadoImportBatch,
    EmpleadoImportRow,
    LiquidacionPrestacion,
    PeriodoNomina,
    ResolucionDIAN,
)
from apps.empleados.services.liquidacion_formal import LiquidacionFormalService
from apps.empleados.services.resolucion_alertas import alerta_resolucion
from apps.empresa.models import Area, Sede

from ..choices import (
    AFP_CHOICES,
    ARL_CHOICES,
    EPS_CHOICES,
    MOTIVO_RETIRO_CHOICES,
    RIESGO_ARL_CHOICES,
)

# Datos personales del empleado que el rol VISOR no ve (decision del usuario 2026-10-27).
CAMPOS_PERSONALES_RESERVADOS = (
    "numero_documento",
    "email",
    "telefono",
    "eps",
    "afp",
    "arl",
    "nivel_riesgo_arl",
    "motivo_retiro",
)


def ocultar_datos_personales(data, context):
    request = context.get("request")
    if request is not None and get_rol(request.user) not in ("ADMIN", "OPERADOR"):
        for campo in CAMPOS_PERSONALES_RESERVADOS:
            data.pop(campo, None)
    return data


class NullableUUIDField(serializers.UUIDField):
    """UUIDField que convierte cadena vacia en None (util con FormData/HTMX)."""

    def to_internal_value(self, data):
        if data == "" or data is None:
            return None
        return super().to_internal_value(data)


class UUIDOrPKRelatedField(serializers.PrimaryKeyRelatedField):
    """Campo relacionado que acepta UUID publico o PK interno en formularios legacy."""

    def get_queryset(self):
        queryset = super().get_queryset()
        return queryset

    def to_internal_value(self, data):
        if data in (None, ""):
            if self.allow_null:
                return None
            self.fail("required")

        data_str = str(data).strip()

        # WARNING: UUID-Safe: Detectar si es UUID (tiene guiones) o PK entero
        if "-" in data_str and not data_str.isdigit():
            # Es un UUID - buscar por uuid field
            queryset = self.get_queryset()
            try:
                obj = queryset.get(uuid=data_str)
                return obj
            except Exception as e:
                # Manejar tanto DoesNotExist como otros errores
                import sys

                print(
                    f"[DEBUG] UUID lookup failed: uuid='{data_str}', error={type(e).__name__}: {e}",
                    file=sys.stderr,
                )
                self.fail("does_not_exist", pk_value=data)

        # Es un PK entero - usar el metodo parent
        return super().to_internal_value(data)


# ==============================================================================
# EXTENDED NORMALIZATION MIXIN (Module-specific enhancements)
# ==============================================================================
class NormalizationMixin(BaseMixin):
    """
    WARNING: v2.60: Extiende mixin base con normalizaciones específicas de Empleados.
    """

    def normalize_data(self, attrs):
        """
        Extiende normalize_data canónico con:
        - Capitalización de nombres
        - Validación de email
        - Normalización de decimales (dias_laborados)
        """
        # Llamar al método base para normalización estándar
        attrs = super().normalize_data(attrs)

        for key, value in attrs.items():
            if isinstance(value, str):
                # Capitalizar nombres (primer letra mayuscula, resto minusculas)
                if (
                    key
                    in [
                        "primer_nombre",
                        "segundo_nombre",
                        "primer_apellido",
                        "segundo_apellido",
                        "cargo",
                    ]
                    and value
                ):
                    attrs[key] = value.title()

                # Validar formato de email (redundante con validate_email, pero mantenido para seguridad)
                if key == "email" and value:
                    try:
                        EmailValidator()(value)
                    except DjangoValidationError:
                        raise serializers.ValidationError(
                            {key: ["El formato del email no es válido."]}
                        ) from None

            # Normalizar campos decimales (dias_laborados permite decimales 0.1-30)
            if key in ["dias_laborados"] and value is not None:
                try:
                    attrs[key] = Decimal(str(value))
                except ValueError, InvalidOperation, TypeError:
                    raise serializers.ValidationError(
                        {
                            key: [
                                f"El campo {key} debe ser un número válido (permite decimales, ej: 15.5)."
                            ]
                        }
                    ) from None

        return attrs


class EmpleadoListSerializer(serializers.ModelSerializer):
    """
    WARNING: v2.60: Serializer optimizado para LISTAS (Tabulator Factory).
    Solo incluye campos estrictamente necesarios para la tabla del frontend.
    Campos alineados con EMPLEADO_LIST_FIELDS de services.py.
    Fase 2: Expone indicadores de estado para habilitar acciones secuenciales.
    """

    nombre_completo = serializers.ReadOnlyField()
    tipo_doc_display = serializers.CharField(source="get_tipo_documento_display", read_only=True)
    estado_display = serializers.CharField(source="get_estado_display", read_only=True)

    # Sede and Area display fields (FASE 2: API & Serializacion)
    sede_nombre = serializers.CharField(source="sede.nombre", read_only=True, allow_null=True)
    area_nombre = serializers.CharField(source="area.nombre", read_only=True, allow_null=True)

    # Foto de perfil — URL relativa para el avatar en Tabulator
    foto_url = serializers.SerializerMethodField()

    # Indicadores de estado procedentes de anotaciones en services.py
    # Determinan la visibilidad de botones: Crear Contrato -> Registrar Nomina -> Historial
    tiene_contrato_activo = serializers.BooleanField(read_only=True)
    tiene_nominas_registradas = serializers.BooleanField(read_only=True)
    contrato_activo_uuid = serializers.UUIDField(read_only=True, allow_null=True)
    cargo = serializers.CharField(read_only=True, allow_null=True)

    def get_foto_url(self, obj) -> str | None:
        if not obj.foto:
            return None
        request = self.context.get("request")
        return request.build_absolute_uri(obj.foto.url) if request else obj.foto.url

    class Meta:
        model = Empleado
        # Sin UniqueTogetherValidator automatico: la unicidad la validan
        # validate()/Service Layer con sus propios mensajes.
        validators = []
        fields = (
            "id",
            "uuid",
            "tipo_documento",
            "tipo_doc_display",
            "numero_documento",
            "primer_nombre",
            "primer_apellido",
            "nombre_completo",
            "estado",
            "estado_display",
            "fecha_ingreso",
            "foto_url",
            "tiene_contrato_activo",
            "tiene_nominas_registradas",
            "contrato_activo_uuid",
            "email",
            "telefono",
            "cargo",
            "sede_nombre",
            "area_nombre",
        )
        read_only_fields = [
            "id",
            "uuid",
            "nombre_completo",
            "tipo_doc_display",
            "estado_display",
            "foto_url",
            "tiene_contrato_activo",
            "tiene_nominas_registradas",
            "contrato_activo_uuid",
            "email",
            "telefono",
            "cargo",
            "sede_nombre",
            "area_nombre",
        ]

    def to_representation(self, instance):
        return ocultar_datos_personales(super().to_representation(instance), self.context)


class EmpleadoMasterCountSerializer(serializers.ModelSerializer):
    """
    Serializer minimo para las tablas Master de los split-pane Master-Detail
    de Nominas y Liquidaciones (EmpleadoViewSet.con_nominas_dt()/
    con_liquidaciones_dt()) -- solo lo que el Master necesita mostrar/ordenar:
    nombre, documento y el contador anotado por la vista (total_nominas o
    total_liquidaciones, segun cual de las 2 acciones lo pobló). El panel
    Detail (historial del empleado seleccionado) sigue en django-tables2 +
    HTMX, ver docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md.
    """

    total_nominas = serializers.IntegerField(read_only=True, default=0)
    total_liquidaciones = serializers.IntegerField(read_only=True, default=0)

    class Meta:
        model = Empleado
        # Sin UniqueTogetherValidator automatico: la unicidad la validan
        # validate()/Service Layer con sus propios mensajes.
        validators = []
        fields = (
            "id",
            "uuid",
            "primer_nombre",
            "primer_apellido",
            "numero_documento",
            "total_nominas",
            "total_liquidaciones",
        )
        read_only_fields = fields


class ContratoNestedSerializer(NormalizationMixin, serializers.ModelSerializer):
    """
    WARNING: v2.60: Serializer para gestion de contratos vinculados a empleados.
    Campos alineados con CONTRATO_DETAIL_FIELDS de services.py.
    Aplica NormalizationMixin para sanitizar datos de entrada.

    WARNING: v2.95: La creacion se maneja en perform_create del ViewSet usando service layer.
    Este serializer solo valida y serializa datos.
    """

    tipo_display = serializers.CharField(source="get_tipo_display", read_only=True)
    estado_display = serializers.CharField(source="get_estado_display", read_only=True)
    empleado_nombre = serializers.CharField(source="empleado.nombre_completo", read_only=True)

    # WARNING: v2.60: Campo empleado - puede venir como ID o UUID desde FormData
    empleado = UUIDOrPKRelatedField(
        queryset=Empleado.objects.none(),
        required=True,
        help_text="ID o UUID del empleado (puede venir como string/UUID desde FormData)",
    )

    # WARNING: v2.95: Campos opcionales con valores por defecto (valores en COP)
    auxilio_transporte = serializers.DecimalField(
        max_digits=12,
        decimal_places=2,
        required=False,
        default=0,
        help_text="Auxilio de transporte en COP",
    )
    prestamos_empresa = serializers.DecimalField(
        max_digits=12,
        decimal_places=2,
        required=False,
        default=0,
        help_text="Prestamos de la empresa en COP",
    )
    fecha_fin = serializers.DateField(required=False, allow_null=True)
    archivo_pdf = serializers.FileField(required=False, allow_null=True)
    plantilla_uuid = serializers.UUIDField(
        write_only=True,
        required=False,
        allow_null=True,
        help_text="Plantilla de reglas del contrato; sin ella se usa la vigente de su tipo.",
    )
    plantilla_resumen = serializers.SerializerMethodField()

    class Meta:
        model = Contrato
        fields = (
            "id",
            "uuid",
            "empleado",
            "empleado_nombre",
            "tipo",
            "tipo_display",
            "fecha_inicio",
            "fecha_fin",
            "salario_mensual",
            "auxilio_transporte",
            "prestamos_empresa",
            "cargo",
            "archivo_pdf",
            "estado",
            "estado_display",
            "activo",
            "horas_semanales",
            "plantilla_uuid",
            "plantilla_resumen",
        )
        read_only_fields = ("id", "uuid", "estado_display", "activo", "empleado_nombre")

    def to_internal_value(self, data):
        # El formulario manda "" cuando se deja la plantilla automatica.
        if hasattr(data, "get") and data.get("plantilla_uuid") == "":
            data = data.copy()
            data.pop("plantilla_uuid")
        return super().to_internal_value(data)

    def get_plantilla_resumen(self, obj) -> dict | None:
        """Plantilla con la que se creo el contrato (copia guardada al crearlo)."""
        copia = obj.plantilla_snapshot
        if not copia:
            return None
        return {k: copia.get(k) for k in ("uuid", "nombre", "version", "ambito")}

    def __init__(self, *args, **kwargs):
        """Inicializa querysets optimizados."""
        super().__init__(*args, **kwargs)
        if "empleado" in self.fields:
            self.fields["empleado"].queryset = Empleado.objects.all().only(
                "id", "uuid", "primer_nombre", "primer_apellido"
            )

    def validate(self, attrs):
        """
        WARNING: v2.60: Zero Trust - Normalizacion estricta y validacion antes de persistir.
        """
        attrs = self.normalize_data(attrs)

        # WARNING: v2.60: Validar un solo contrato ACTIVO por empleado (DB constraint)
        if attrs.get("estado") == "ACTIVO":
            empleado = attrs.get("empleado")
            if empleado:
                qs = Contrato.objects.filter(
                    empleado=empleado,
                    estado="ACTIVO",
                ).only("id")
                if self.instance:
                    qs = qs.exclude(pk=self.instance.pk)
                if qs.exists():
                    raise serializers.ValidationError(
                        {
                            "estado": "Este empleado ya tiene un contrato ACTIVO. Debe finalizarlo antes de crear uno nuevo."
                        }
                    )

        return attrs

    def validate_empleado(self, value):
        """WARNING: v2.60: Validacion estricta del empleado."""
        if value is None:
            return value

        return value

    # WARNING: v2.95: NO implementar create() aqui - se maneja en perform_create del ViewSet
    # El ViewSet usa gestionar_contrato_service para crear el contrato

    def update(self, instance, validated_data):
        """
        WARNING: v2.40: Solo permitir edicion si el contrato esta ACTIVO.
        """
        nuevo_estado = validated_data.get("estado", instance.estado)

        if instance.estado != "ACTIVO" and nuevo_estado != "ACTIVO":
            campos_editables = {"estado"}
            campos_modificados = set(validated_data.keys()) - campos_editables
            if campos_modificados:
                raise serializers.ValidationError(
                    {
                        "estado": f"No se puede editar un contrato {instance.estado.lower()}. Solo se puede cambiar su estado."
                    }
                )

        if "estado" in validated_data:
            validated_data["activo"] = validated_data["estado"] == "ACTIVO"

        return super().update(instance, validated_data)


class DevengoSerializer(NormalizationMixin, serializers.ModelSerializer):
    """
    WARNING: v2.60: Serializer de Nomina vinculado a Contrato.
    Campos alineados con DEVENGO_DETAIL_FIELDS de services.py.
    Aplica NormalizationMixin para sanitizar datos de entrada.

    WARNING: Zero Trust: Los valores calculados (salario_base, auxilio_transporte, salud_empleado,
    pension_empleado, neto_pagar) son READ_ONLY. El backend los calcula en perform_create usando
    la capa de servicio (calcular_liquidacion_nomina). El frontend NUNCA debe enviar estos valores.

    v2.40: Los valores proporcionales se calculan desde la logica de servicio.
    WARNING: v2.95: Todos los valores monetarios estan en COP (Pesos Colombianos).
    """

    # WARNING: v2.60: Campos requeridos
    # required=False: puede derivarse automaticamente de fecha_inicio en el viewset
    periodo_mes = serializers.CharField(
        required=False,
        allow_blank=True,
        help_text="Periodo YYYY-MM — se deriva de fecha_inicio si no se envia",
    )
    fecha_pago = serializers.DateField(required=True)
    dias_laborados = serializers.DecimalField(
        max_digits=5,
        decimal_places=2,
        required=True,
        help_text="Dias laborados (0.5-31, permite decimales)",
    )
    empleado = UUIDOrPKRelatedField(
        queryset=Empleado.objects.none(), required=True, help_text="ID o UUID del empleado"
    )
    contrato = UUIDOrPKRelatedField(
        queryset=Contrato.objects.none(), required=True, help_text="ID o UUID del contrato activo"
    )
    # mision auditoria nomina "correccion arquitectonica" (2026-09-10): antes
    # de este campo, la UNICA forma de vincular un Devengo a un PeriodoNomina
    # era preliquidar_periodo() (forzaba dias_laborados=30 para TODOS). Este
    # campo habilita la liquidacion INDIVIDUAL dentro de un periodo -- cada
    # empleado con sus propios dias_laborados (8, 15, 5...), el periodo es
    # solo el contenedor administrativo, nunca determina los dias.
    periodo = UUIDOrPKRelatedField(
        queryset=PeriodoNomina.objects.none(),
        required=False,
        allow_null=True,
        help_text="UUID del PeriodoNomina al que pertenece esta liquidacion (opcional)",
    )
    periodo_info = serializers.SerializerMethodField()

    def get_periodo_info(self, obj) -> dict | None:
        p = obj.periodo
        if not p:
            return None
        return {"uuid": str(p.uuid), "periodo_mes": p.periodo_mes, "estado": p.estado}

    # WARNING: v2.60: Campos calculados - READ_ONLY
    salario_base = serializers.DecimalField(max_digits=12, decimal_places=2, read_only=True)
    auxilio_transporte = serializers.DecimalField(max_digits=12, decimal_places=2, read_only=True)
    salud_empleado = serializers.DecimalField(max_digits=12, decimal_places=2, read_only=True)
    pension_empleado = serializers.DecimalField(max_digits=12, decimal_places=2, read_only=True)
    neto_pagar = serializers.DecimalField(max_digits=12, decimal_places=2, read_only=True)
    prima_servicios = serializers.DecimalField(max_digits=12, decimal_places=2, read_only=True)
    liquidaciones_neto = serializers.DecimalField(max_digits=12, decimal_places=2, read_only=True)
    # Liquidaciones que van en esta nomina (prima, cesantias, vacaciones, definitiva): se leen aqui y se
    # piden con `liquidaciones_uuid` (la lista completa que debe quedar enlazada).
    liquidaciones = serializers.SerializerMethodField()
    liquidaciones_uuid = serializers.ListField(
        child=serializers.UUIDField(), write_only=True, required=False
    )
    # El formulario HTML no envia una lista vacia: con esta marca, «ninguna marcada» = quitar todas.
    liquidaciones_gestionadas = serializers.BooleanField(write_only=True, required=False)

    @extend_schema_field(serializers.ListField(child=serializers.DictField()))
    def get_liquidaciones(self, obj):
        from apps.empleados.services.prima_nomina_service import LiquidacionNominaService

        return LiquidacionNominaService.detalle(obj)

    # Campos de presentación (read-only, cross-model via select_related)
    empleado_uuid = serializers.UUIDField(source="empleado.uuid", read_only=True)
    empleado_nombre = serializers.CharField(source="empleado.nombre_completo", read_only=True)
    empleado_documento = serializers.CharField(source="empleado.numero_documento", read_only=True)
    contrato_tipo = serializers.CharField(source="contrato.tipo", read_only=True)
    contrato_tipo_display = serializers.CharField(
        source="contrato.get_tipo_display", read_only=True
    )
    contrato_cargo = serializers.CharField(source="contrato.cargo", read_only=True)

    # WARNING: v2.95: Campos opcionales con valores por defecto
    prestamos = serializers.DecimalField(
        max_digits=12,
        decimal_places=2,
        required=False,
        default=0,
        help_text="Prestamos descontados en COP",
    )
    descuentos_operativos = serializers.DecimalField(
        max_digits=12,
        decimal_places=2,
        required=False,
        default=0,
        help_text="Descuentos operativos en COP",
    )
    otros_devengos = serializers.DecimalField(
        max_digits=12,
        decimal_places=2,
        required=False,
        default=0,
        help_text="Otros devengos en COP",
    )
    observaciones = serializers.CharField(required=False, allow_blank=True)
    fecha_inicio = serializers.DateField(required=False, allow_null=True)
    fecha_fin = serializers.DateField(required=False, allow_null=True)

    # Horas extras y recargos (Decreto 2663/1950 - normativa colombiana)
    horas_extras_diurnas = serializers.DecimalField(
        max_digits=6, decimal_places=2, required=False, default=0
    )
    horas_extras_nocturnas = serializers.DecimalField(
        max_digits=6, decimal_places=2, required=False, default=0
    )
    recargo_nocturno_horas = serializers.DecimalField(
        max_digits=6, decimal_places=2, required=False, default=0
    )
    recargo_festivo_horas = serializers.DecimalField(
        max_digits=6, decimal_places=2, required=False, default=0
    )
    valor_horas_extras = serializers.DecimalField(max_digits=12, decimal_places=2, read_only=True)

    # DEUDA-31: aprobacion/pago INDIVIDUAL de este Devengo -- read-only,
    # solo se cambia via las acciones dedicadas del ViewSet
    # (enviar-revision/Centro de Aprobaciones/marcar-pagado), igual
    # criterio que PeriodoNominaSerializer con su propio estado.
    estado_pago_display = serializers.CharField(source="get_estado_pago_display", read_only=True)
    aprobado_por_nombre = serializers.SerializerMethodField()
    pagado_por_nombre = serializers.SerializerMethodField()

    def _nombre_perfil_pago(self, perfil):
        if not perfil:
            return None
        nombre = f"{perfil.user.first_name} {perfil.user.last_name}".strip() if perfil.user else ""
        return nombre or (perfil.user.email if perfil.user else None)

    def get_aprobado_por_nombre(self, obj) -> str | None:
        return self._nombre_perfil_pago(obj.aprobado_por)

    def get_pagado_por_nombre(self, obj) -> str | None:
        return self._nombre_perfil_pago(obj.pagado_por)

    def __init__(self, *args, **kwargs):
        """WARNING: v2.60: Inicializar querysets dinamicamente para validacion Zero Trust."""
        super().__init__(*args, **kwargs)
        if "empleado" in self.fields:
            self.fields["empleado"].queryset = Empleado.objects.filter().only(
                "id", "uuid", "estado", "primer_nombre", "primer_apellido"
            )
        if "contrato" in self.fields:
            # Solo contratos ACTIVOS son válidos para registrar nómina.
            # Esto rechaza el FK antes de llegar a validate_contrato.
            self.fields["contrato"].queryset = (
                Contrato.objects.filter(
                    estado="ACTIVO",
                    activo=True,
                )
                .select_related("empleado")
                .only(
                    "id",
                    "uuid",
                    "empleado_id",
                    "empleado__id",
                    "estado",
                    "activo",
                    "salario_mensual",
                    "auxilio_transporte",
                    "prestamos_empresa",
                    "tipo",
                    "horas_semanales",
                )
            )
        if "periodo" in self.fields:
            self.fields["periodo"].queryset = PeriodoNomina.objects.filter().only(
                "id", "uuid", "estado", "periodo_mes"
            )

    class Meta:
        model = Devengo
        fields = (
            # Identificación
            "id",
            "uuid",
            # Relaciones
            "empleado",
            "contrato",
            # Info presentación (read-only)
            "empleado_uuid",
            "empleado_nombre",
            "empleado_documento",
            "contrato_tipo",
            "contrato_tipo_display",
            "contrato_cargo",
            # Período
            "periodo_mes",
            "periodo",
            "periodo_info",
            "fecha_pago",
            "dias_laborados",
            # Devengos
            "salario_base",
            "auxilio_transporte",
            "otros_devengos",
            "prima_servicios",
            "liquidaciones_neto",
            "liquidaciones",
            "liquidaciones_uuid",
            "liquidaciones_gestionadas",
            # Horas extras y recargos
            "horas_extras_diurnas",
            "horas_extras_nocturnas",
            "recargo_nocturno_horas",
            "recargo_festivo_horas",
            "valor_horas_extras",
            # Deducciones
            "salud_empleado",
            "pension_empleado",
            "prestamos",
            "descuentos_operativos",
            # Totales y estado
            "observaciones",
            "neto_pagar",
            "anulado",
            # Rango de fechas del período
            "fecha_inicio",
            "fecha_fin",
            # DEUDA-31: aprobacion/pago individual
            "estado_pago",
            "estado_pago_display",
            "aprobado_por_nombre",
            "fecha_aprobacion",
            "pagado_por_nombre",
            "fecha_pago_real",
        )
        read_only_fields = (
            "id",
            "uuid",
            "salario_base",
            "auxilio_transporte",
            "salud_empleado",
            "pension_empleado",
            "neto_pagar",
            "prima_servicios",
            "liquidaciones_neto",
            "valor_horas_extras",
            "anulado",
            "empleado_uuid",
            "empleado_nombre",
            "empleado_documento",
            "contrato_tipo",
            "contrato_tipo_display",
            "contrato_cargo",
            "periodo_info",
            "estado_pago",
            "estado_pago_display",
            "aprobado_por_nombre",
            "fecha_aprobacion",
            "pagado_por_nombre",
            "fecha_pago_real",
        )
        # WARNING: mision PERIODOS-NOMINA-01 (2026-09-11): DRF auto-genera un
        # validador desde CADA UniqueConstraint de Devengo.Meta.constraints, y
        # al hacerlo fuerza required=True sobre TODOS sus campos -- incluido
        # 'periodo', que es legitimamente opcional (nullable, flujo historico
        # sin periodo). El nuevo UniqueConstraint uniq_nomina_activo_per_empleado_periodo
        # (agregado para integridad a nivel de DB) rompio la creacion clasica
        # sin periodo con 400 "periodo: Este campo es requerido" pese a su
        # required=False explicito arriba. Se desactiva la auto-generacion:
        # validate() ya implementa manualmente AMBAS reglas de duplicado
        # (periodo FK L428-447, periodo_mes+fecha_pago L465-483) -- los
        # UniqueConstraint de DB quedan como ultima linea de defensa (race
        # conditions/escritura directa), no como fuente de validadores DRF.
        validators = []

    def validate(self, attrs):
        """
        WARNING: v2.60: Zero Trust - Normalizacion estricta antes de persistir.
        """
        attrs = self.normalize_data(attrs)
        if attrs.pop("liquidaciones_gestionadas", False) and "liquidaciones_uuid" not in attrs:
            attrs["liquidaciones_uuid"] = []

        # mision auditoria nomina "correccion arquitectonica" (2026-09-10):
        # liquidacion individual dentro de un periodo. El periodo es SOLO el
        # contenedor administrativo -- nunca fuerza dias_laborados (ver
        # dias_laborados arriba, validado independientemente 0.5-31).
        periodo = attrs.get("periodo")
        if periodo:
            if periodo.estado not in ("ABIERTO", "PRELIQUIDADO"):
                raise serializers.ValidationError(
                    {
                        "periodo": f"No se pueden registrar liquidaciones en un periodo en estado {periodo.estado}."
                    }
                )
            empleado_periodo = attrs.get("empleado")
            if empleado_periodo:
                qs_dup = Devengo.objects.filter(
                    empleado=empleado_periodo,
                    periodo=periodo,
                    anulado=False,
                ).only("id")
                if self.instance:
                    qs_dup = qs_dup.exclude(pk=self.instance.pk)
                if qs_dup.exists():
                    raise serializers.ValidationError(
                        {
                            "periodo": "Este empleado ya tiene una liquidacion registrada en este periodo. Anulela primero para volver a liquidar."
                        }
                    )

        # Validar formato de periodo_mes (YYYY-MM)
        periodo_mes = attrs.get("periodo_mes")
        if periodo_mes and not re.match(r"^\d{4}-\d{2}$", periodo_mes):
            raise serializers.ValidationError(
                {"periodo_mes": ["El periodo debe tener el formato YYYY-MM (ej: 2024-01)."]}
            )

        # Validar rango de dias_laborados (0.5 - 31, Colombia admite meses de 31 dias)
        dias_laborados = attrs.get("dias_laborados")
        if dias_laborados is not None and (
            dias_laborados < Decimal("0.5") or dias_laborados > Decimal("31")
        ):
            raise serializers.ValidationError(
                {"dias_laborados": ["Los dias laborados deben estar entre 0.5 y 31."]}
            )

        # WARNING: v2.60: Validar unicidad (empleado, periodo_mes, fecha_pago)
        # Evita duplicados en la misma tanda de pago
        empleado = attrs.get("empleado")
        periodo = attrs.get("periodo_mes")
        fecha = attrs.get("fecha_pago")
        if empleado and periodo and fecha:
            qs = Devengo.objects.filter(
                empleado=empleado,
                periodo_mes=periodo,
                fecha_pago=fecha,
                anulado=False,
            ).only("id")
            if self.instance:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                raise serializers.ValidationError(
                    {
                        "fecha_pago": f"Ya existe una nomina registrada para este empleado en el periodo {periodo} con fecha {fecha}."
                    }
                )

        return attrs

    def validate_empleado(self, value):
        """Valida que el empleado tenga contrato activo antes de registrar nomina."""
        if value is None:
            return value

        # Garantia: no se puede registrar nomina a un empleado sin contrato activo.
        # Espejo de la logica del selector get_disponibles_para_periodo en el frontend.
        tiene_contrato = (
            Contrato.objects.filter(
                empleado_id=value.id,
                estado="ACTIVO",
                activo=True,
            )
            .only("id")
            .exists()
        )
        if not tiene_contrato:
            raise serializers.ValidationError(
                "El empleado no tiene un contrato activo. "
                "Cree un contrato antes de registrar nomina."
            )

        return value

    def validate_contrato(self, value):
        """Valida estado activo y vinculacion contrato-empleado."""
        if value is None:
            return value

        # El queryset ya filtra estado='ACTIVO', pero la validacion explicita garantiza
        # que tampoco llegue un contrato inactivo por bypass directo del API.
        if value.estado != "ACTIVO" or not value.activo:
            raise serializers.ValidationError(
                f"El contrato seleccionado no esta activo (estado: {value.estado}). "
                f"Solo se puede registrar nomina con un contrato ACTIVO."
            )

        # Validar que el contrato pertenezca al empleado enviado en el mismo payload.
        empleado = self.initial_data.get("empleado") if hasattr(self, "initial_data") else None
        if empleado:
            empleado_id = None
            if isinstance(empleado, int):
                empleado_id = empleado
            elif isinstance(empleado, str) and empleado.isdigit():
                empleado_id = int(empleado)
            elif hasattr(empleado, "id"):
                empleado_id = empleado.id
            elif isinstance(empleado, str):
                # Buscar por UUID si se envio como UUID
                empleado_id = (
                    Empleado.objects.filter(uuid=empleado).values_list("id", flat=True).first()
                )

            if empleado_id and value.empleado_id != empleado_id:
                raise serializers.ValidationError(
                    "El contrato seleccionado no pertenece al empleado especificado."
                )

        return value


class EmpleadoDetailSerializer(NormalizationMixin, serializers.ModelSerializer):
    """
    WARNING: v2.60: Serializer completo para DETALLE/EDICION de Empleados.
    Campos alineados con EMPLEADO_DETAIL_FIELDS de services.py.
    Aplica NormalizationMixin para sanitizar datos de entrada.

    WARNING: v2.95: Incluye campos de seguridad social (EPS, AFP, ARL).
    """

    contratos = ContratoNestedSerializer(many=True, read_only=True)
    nombre_completo = serializers.ReadOnlyField()

    # Sede and Area fields (Fase 2: API & Serializacion)
    sede = UUIDOrPKRelatedField(
        queryset=Sede.objects.none(),
        required=False,
        allow_null=True,
        help_text="ID o UUID de la sede",
    )

    # Resolucion DIAN — Nomina Electronica (DSPNE)
    resolucion_dian = UUIDOrPKRelatedField(
        queryset=ResolucionDIAN.objects.none(),
        required=False,
        allow_null=True,
        help_text="UUID de la ResolucionDIAN asignada para DSPNE de este empleado",
    )
    resolucion_dian_info = serializers.SerializerMethodField()

    def get_resolucion_dian_info(self, obj) -> dict | None:
        r = obj.resolucion_dian
        if not r:
            return None
        return {
            "uuid": str(r.uuid),
            "numero_resolucion": r.numero_resolucion,
            "prefijo": r.prefijo,
            "vigente": r.vigente,
            "consecutivo": r.consecutivo,
            "rango_hasta": r.rango_hasta,
        }

    area = UUIDOrPKRelatedField(
        queryset=Area.objects.none(),
        required=False,
        allow_null=True,
        help_text="ID o UUID del area",
    )
    sede_nombre = serializers.CharField(source="sede.nombre", read_only=True, allow_null=True)
    area_nombre = serializers.CharField(source="area.nombre", read_only=True, allow_null=True)

    # Foto de perfil — ImageField writable + URL read-only
    foto = serializers.ImageField(required=False, allow_null=True, use_url=True)
    foto_url = serializers.SerializerMethodField()

    def get_foto_url(self, obj) -> str | None:
        if not obj.foto:
            return None
        request = self.context.get("request")
        return request.build_absolute_uri(obj.foto.url) if request else obj.foto.url

    # Campos opcionales
    segundo_nombre = serializers.CharField(required=False, allow_blank=True, allow_null=False)
    segundo_apellido = serializers.CharField(required=False, allow_blank=True, allow_null=False)
    telefono = serializers.CharField(required=False, allow_blank=True, allow_null=False)
    fecha_retiro = serializers.DateField(required=False, allow_null=True)
    motivo_retiro = serializers.ChoiceField(
        choices=MOTIVO_RETIRO_CHOICES, required=False, allow_null=True, allow_blank=True
    )

    # WARNING: v2.95: Campos de seguridad social
    eps = serializers.ChoiceField(choices=EPS_CHOICES, required=True)
    afp = serializers.ChoiceField(choices=AFP_CHOICES, required=True)
    arl = serializers.ChoiceField(choices=ARL_CHOICES, required=True)
    nivel_riesgo_arl = serializers.ChoiceField(
        choices=RIESGO_ARL_CHOICES, required=False, default="I"
    )

    def __init__(self, *args, **kwargs):
        """WARNING: v2.60: Inicializar querysets dinamicamente para validacion Zero Trust."""
        super().__init__(*args, **kwargs)
        if "sede" in self.fields:
            self.fields["sede"].queryset = Sede.objects.all().only("id", "uuid", "nombre")
        if "area" in self.fields:
            self.fields["area"].queryset = (
                Area.objects.all()
                .select_related("sede")
                .only("id", "uuid", "nombre", "sede_id", "sede__id", "sede__uuid")
            )
        if "resolucion_dian" in self.fields:
            self.fields["resolucion_dian"].queryset = ResolucionDIAN.objects.filter().only(
                "id",
                "uuid",
                "numero_resolucion",
                "prefijo",
                "vigente",
                "consecutivo",
                "rango_hasta",
            )

    class Meta:
        model = Empleado
        # Sin UniqueTogetherValidator automatico: la unicidad la validan
        # validate()/Service Layer con sus propios mensajes.
        validators = []
        fields = (
            "id",
            "uuid",
            "tipo_documento",
            "numero_documento",
            "primer_nombre",
            "segundo_nombre",
            "primer_apellido",
            "segundo_apellido",
            "email",
            "telefono",
            "eps",
            "afp",
            "arl",
            "nivel_riesgo_arl",
            "estado",
            "fecha_ingreso",
            "fecha_retiro",
            "motivo_retiro",
            "foto",
            "foto_url",
            "nombre_completo",
            "contratos",
            "sede",
            "area",
            "sede_nombre",
            "area_nombre",
            "resolucion_dian",
            "resolucion_dian_info",
        )
        read_only_fields = (
            "id",
            "uuid",
            "nombre_completo",
            "contratos",
            "foto_url",
            "sede_nombre",
            "area_nombre",
            "resolucion_dian_info",
        )

    def to_representation(self, instance):
        data = super().to_representation(instance)
        request = self.context.get("request")
        # Los contratos traen el salario: VISOR no los ve.
        if request is not None and get_rol(request.user) not in ("ADMIN", "OPERADOR"):
            data.pop("contratos", None)
        return ocultar_datos_personales(data, self.context)

    def validate(self, attrs):
        """Zero Trust — normaliza y verifica unicidad antes de persistir."""
        attrs = self.normalize_data(attrs)

        tipo = attrs.get("tipo_documento")
        numero = attrs.get("numero_documento")

        if tipo and numero:
            qs = Empleado.objects.filter(tipo_documento=tipo, numero_documento=numero).only(
                "id", "primer_nombre", "primer_apellido", "estado"
            )
            if self.instance:
                qs = qs.exclude(pk=self.instance.pk)

            conflicting = qs.first()
            if conflicting:
                nombre = f"{conflicting.primer_nombre} {conflicting.primer_apellido}".strip()
                estado = conflicting.estado
                if estado == "RETIRADO":
                    msg = (
                        f"El documento {tipo} {numero} pertenece a {nombre} (RETIRADO). "
                        f"Reactive ese empleado en lugar de crear uno nuevo."
                    )
                else:
                    msg = f"El documento {tipo} {numero} ya esta registrado para {nombre}."
                raise serializers.ValidationError({"numero_documento": msg})

        # DSV (Double Semantic Verification) para Sede y Area
        sede = attrs.get("sede")
        area = attrs.get("area")

        if area:
            if not sede:
                raise serializers.ValidationError(
                    {"sede": "Debe seleccionar una sede si selecciona un area."}
                )
            if area.sede_id != sede.id:
                raise serializers.ValidationError(
                    {"area": "El area seleccionada no pertenece a la sede seleccionada."}
                )

        # mision auditoria nomina FASE 22 (2026-09-10): retirar un empleado
        # exige motivo_retiro + fecha_retiro -- ya no basta con estado=RETIRADO
        # (ver EmpleadoBusinessService.retirar_empleado(), unica fuente de
        # verdad de esta regla; se repite aqui para dar el error en el punto
        # mas temprano posible, no para duplicar la logica de negocio).
        estado_actual = self.instance.estado if self.instance else None
        if attrs.get("estado") == "RETIRADO" and estado_actual != "RETIRADO":
            if not attrs.get("motivo_retiro"):
                raise serializers.ValidationError(
                    {"motivo_retiro": "Motivo de retiro requerido para retirar un empleado."}
                )
            if not attrs.get("fecha_retiro"):
                raise serializers.ValidationError(
                    {"fecha_retiro": "Fecha de retiro requerida para retirar un empleado."}
                )

        return attrs

    def validate_email(self, value):
        """WARNING: v2.60: Validacion estricta de formato de email."""
        if value:
            try:
                EmailValidator()(value.strip())
            except DjangoValidationError:
                raise serializers.ValidationError("El formato del email no es valido.") from None
        return value


class ResolucionDIANSerializer(BaseMixin, serializers.ModelSerializer):
    uuid = serializers.UUIDField(read_only=True)
    # Rediseño UI (2026-10-29): aviso de vencimiento / consecutivos por agotarse.
    alerta = serializers.SerializerMethodField()

    @extend_schema_field(
        inline_serializer(
            "AlertaResolucionDIAN",
            {
                "nivel": serializers.CharField(),
                "mensaje": serializers.CharField(),
                "numeros_disponibles": serializers.IntegerField(),
                "dias_para_vencer": serializers.IntegerField(),
            },
        )
    )
    def get_alerta(self, obj) -> dict:
        return alerta_resolucion(obj)

    class Meta:
        model = ResolucionDIAN
        fields = [
            "id",
            "uuid",
            "prefijo",
            "rango_desde",
            "rango_hasta",
            "consecutivo",
            "numero_resolucion",
            "fecha_resolucion",
            "fecha_inicio",
            "fecha_fin",
            "vigente",
            "alerta",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "uuid", "consecutivo", "created_at", "updated_at"]

    def validate(self, attrs):
        rango_desde = attrs.get("rango_desde")
        rango_hasta = attrs.get("rango_hasta")
        if rango_desde is not None and rango_hasta is not None and rango_desde > rango_hasta:
            raise serializers.ValidationError(
                {"rango_desde": "El rango desde no puede ser mayor al rango hasta."}
            )
        fecha_inicio = attrs.get("fecha_inicio")
        fecha_fin = attrs.get("fecha_fin")
        if fecha_inicio is not None and fecha_fin is not None and fecha_inicio > fecha_fin:
            raise serializers.ValidationError(
                {"fecha_inicio": "La fecha de inicio no puede ser posterior a la fecha de fin."}
            )
        return attrs


class LiquidacionPrestacionSerializer(BaseMixin, serializers.ModelSerializer):
    uuid = serializers.UUIDField(read_only=True)
    empleado_id = serializers.PrimaryKeyRelatedField(
        source="empleado", queryset=Empleado.objects.all(), required=True
    )
    contrato_id = serializers.PrimaryKeyRelatedField(
        source="contrato", queryset=Contrato.objects.all(), required=True
    )
    tipo_display = serializers.CharField(source="get_tipo_liquidacion_display", read_only=True)
    estado_display = serializers.CharField(source="get_estado_display", read_only=True)
    empleado_nombre = serializers.CharField(source="empleado.nombre_completo", read_only=True)
    contrato_cargo = serializers.CharField(source="contrato.cargo", read_only=True)
    plantilla_uuid = serializers.UUIDField(source="plantilla.uuid", read_only=True, allow_null=True)
    # Nomina que paga esta prima (solo PRIMA_SERVICIOS): se paga con ella, no por separado.
    devengo_uuid = serializers.UUIDField(source="devengo.uuid", read_only=True, allow_null=True)
    en_nomina = serializers.SerializerMethodField()

    def get_en_nomina(self, obj) -> str:
        from apps.empleados.services.prima_nomina_service import LiquidacionNominaService

        return LiquidacionNominaService.resumen(obj)

    class Meta:
        model = LiquidacionPrestacion
        fields = [
            "id",
            "uuid",
            "empleado_id",
            "contrato_id",
            "tipo_liquidacion",
            "tipo_display",
            "fecha_corte",
            "dias_base_calculo",
            "base_salarial",
            "valor_total",
            "estado",
            "estado_display",
            "empleado_nombre",
            "contrato_cargo",
            "desglose_conceptos",
            "observaciones",
            "created_at",
            "updated_at",
            # Regla normativa con la que se calculo (copia inmutable) y la plantilla de origen
            "plantilla_uuid",
            "plantilla_snapshot",
            "devengo_uuid",
            "en_nomina",
            # Hoja oficial de liquidacion (la calcula el servicio al crear)
            "causa_liquidacion",
            "cargo",
            "elaborado_por",
            *LiquidacionFormalService.CAMPOS_MODELO,
        ]
        read_only_fields = [
            "id",
            "uuid",
            "created_at",
            "updated_at",
            "estado",
            "plantilla_snapshot",
        ]


class PeriodoNominaSerializer(NormalizationMixin, serializers.ModelSerializer):
    """
    Serializer para PeriodoNomina (mision nomina 2026-08-21). Solo expone
    los campos que el modelo realmente tiene (FASE 2 de la mision: "no
    agregar campos especulativos") -- estado y campos de auditoria son
    read_only, se cambian exclusivamente via las acciones dedicadas del
    ViewSet (preliquidar/aprobar/marcar-pagado/etc.), nunca por PATCH directo.
    """

    estado_display = serializers.CharField(source="get_estado_display", read_only=True)
    nombre = serializers.CharField(read_only=True)
    creado_por_nombre = serializers.SerializerMethodField()
    aprobado_por_nombre = serializers.SerializerMethodField()
    pagado_por_nombre = serializers.SerializerMethodField()
    # Anotados por PeriodoNominaSelector.get_list() (empleados_count/
    # total_neto_periodo) -- get_queryset() del ViewSet siempre pasa por ese
    # selector (no ramifica por accion), asi que estos 2 campos estan
    # presentes en list/retrieve/dt(). Ver DataTables 3.x en
    # docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md.
    empleados_count = serializers.IntegerField(read_only=True, default=0)
    total_neto_periodo = serializers.DecimalField(
        max_digits=14, decimal_places=2, read_only=True, default=0
    )
    # PLAN_REDISENO_UX_NOMINA (F2): empleados elegibles sin nomina en ESTE
    # periodo, anotado por PeriodoNominaSelector.get_list() -- ver nota ahi.
    pendientes_count = serializers.IntegerField(read_only=True, default=0)

    class Meta:
        model = PeriodoNomina
        # Sin UniqueTogetherValidator automatico: la unicidad la validan
        # validate()/Service Layer con sus propios mensajes.
        validators = []
        fields = [
            "id",
            "uuid",
            "periodo_mes",
            "nombre",
            "fecha_inicio",
            "fecha_fin",
            "fecha_pago",
            "estado",
            "estado_display",
            "empleados_count",
            "total_neto_periodo",
            "pendientes_count",
            "creado_por_nombre",
            "aprobado_por_nombre",
            "pagado_por_nombre",
            "fecha_aprobacion",
            "fecha_pago_real",
            "observaciones",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "uuid",
            "estado",
            "created_at",
            "updated_at",
            "fecha_aprobacion",
            "fecha_pago_real",
        ]

    def _nombre_perfil(self, perfil):
        if not perfil:
            return None
        nombre = f"{perfil.user.first_name} {perfil.user.last_name}".strip() if perfil.user else ""
        return nombre or (perfil.user.email if perfil.user else None)

    def get_creado_por_nombre(self, obj) -> str | None:
        return self._nombre_perfil(obj.creado_por)

    def get_aprobado_por_nombre(self, obj) -> str | None:
        return self._nombre_perfil(obj.aprobado_por)

    def get_pagado_por_nombre(self, obj) -> str | None:
        return self._nombre_perfil(obj.pagado_por)

    def validate_periodo_mes(self, value):
        if not re.match(r"^\d{4}-(0[1-9]|1[0-2])$", value or ""):
            raise serializers.ValidationError("Formato invalido, use YYYY-MM.")
        return value

    def validate(self, attrs):
        fecha_inicio = attrs.get("fecha_inicio")
        fecha_fin = attrs.get("fecha_fin")
        if fecha_inicio and fecha_fin and fecha_inicio > fecha_fin:
            raise serializers.ValidationError(
                {"fecha_fin": "La fecha de fin no puede ser anterior a la fecha de inicio."}
            )
        # G5-03: una 2a quincena (inicia el dia 16) termina SIEMPRE el ultimo dia del mes; enero y
        # marzo se habian creado hasta el 30 y dejaban el 31 sin cubrir.
        ini_ef = fecha_inicio or getattr(self.instance, "fecha_inicio", None)
        fin_ef = fecha_fin or getattr(self.instance, "fecha_fin", None)
        if ini_ef and fin_ef and ini_ef.day == 16:
            import calendar

            ultimo = calendar.monthrange(ini_ef.year, ini_ef.month)[1]
            if (fin_ef.year, fin_ef.month, fin_ef.day) != (ini_ef.year, ini_ef.month, ultimo):
                raise serializers.ValidationError(
                    {
                        "fecha_fin": (
                            f"La segunda quincena debe terminar el ultimo dia del mes "
                            f"({ultimo:02d}/{ini_ef.month:02d}/{ini_ef.year})."
                        )
                    }
                )
        # Auditoria 2026-10-09: nada ataba "periodo_mes" (texto libre YYYY-MM,
        # formulario independiente en offcanvas_crear_periodo.html) a
        # fecha_inicio -- se pudo crear en produccion un periodo real con
        # periodo_mes="2026-02" y fecha_inicio/fecha_fin de septiembre 2026
        # (verificado en vivo). periodo_mes alimenta el limite legal de 31
        # dias y las validaciones de duplicados por mes (business_service.py)
        # -- si no coincide con las fechas reales, esas comparaciones agrupan
        # el mes equivocado.
        periodo_mes = attrs.get("periodo_mes", getattr(self.instance, "periodo_mes", None))
        fecha_inicio_efectiva = fecha_inicio or getattr(self.instance, "fecha_inicio", None)
        if periodo_mes and fecha_inicio_efectiva:
            mes_real = fecha_inicio_efectiva.strftime("%Y-%m")
            if periodo_mes != mes_real:
                raise serializers.ValidationError(
                    {
                        "periodo_mes": (
                            f'El Mes del Periodo ("{periodo_mes}") no coincide con el mes de '
                            f'la Fecha Inicio ("{mes_real}"). Deben ser el mismo mes.'
                        )
                    }
                )
        return attrs


class EmpleadoImportRowSerializer(serializers.ModelSerializer):
    """
    Fila de un lote de importacion de empleados (PLAN_IMPORTAR_EXPORTAR_
    EMPLEADOS_EXCEL_CSV_LOOP.md). Solo lectura -- las filas se crean/
    transicionan via el flujo preview/validate/commit, nunca por POST
    directo a este serializer.
    """

    matched_empleado_uuid = serializers.UUIDField(
        source="matched_empleado.uuid", read_only=True, allow_null=True
    )
    matched_empleado_nombre = serializers.CharField(
        source="matched_empleado.nombre_completo", read_only=True, allow_null=True
    )

    class Meta:
        model = EmpleadoImportRow
        fields = (
            "uuid",
            "row_number",
            "raw_data",
            "normalized_data",
            "status",
            "matched_empleado_uuid",
            "matched_empleado_nombre",
            "error_code",
            "error_message",
            "created_at",
        )
        read_only_fields = fields


class EmpleadoImportBatchSerializer(serializers.ModelSerializer):
    """Resumen de un lote de importacion de empleados (estado + progreso)."""

    class Meta:
        model = EmpleadoImportBatch
        fields = (
            "uuid",
            "filename",
            "format",
            "status",
            "rows_total",
            "rows_valid",
            "rows_invalid",
            "rows_created",
            "rows_duplicate",
            "created_at",
            "finished_at",
            "metadata",
        )
        read_only_fields = fields
