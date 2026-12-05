"""
Serializers de la app empresa.

Contrato canonico de datos empresariales: las demas apps lo consumen via API
o via apps.empresa.services (get_empresa_emisor_data).
"""

import re
from decimal import Decimal

from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from rest_framework import serializers

from apps.core.api.utils import NormalizationMixin, UUIDOrPKRelatedField
from apps.core.api.validadores_rut import (
    CamposRutValidacionMixin,
    ResponsabilidadesRutValidacionMixin,
)
from apps.empresa.models import Area, Empresa, MailInboxConfig, Sede

EMPRESA_FIELDS = (
    "id",
    "razon_social",
    "nit",
    "dv",
    "direccion",
    "ciudad",
    "departamento",
    "telefono",
    "email",
    "email_contacto",
    "activa",
    "regimen_tributario",
    "moneda",
)


# Datos sueltos que trae el RUT y que el formulario de la empresa captura (datos_rut solo se escribe por desde-rut).
CAMPOS_RUT = (
    "nombre_comercial",
    "sigla",
    "tipo_persona",
    "pais",
    "codigo_municipio",
    "direccion_seccional",
    "fecha_inicio_actividad",
    "responsabilidades_rut",
    "representante_legal_nombre",
    "representante_legal_tipo_documento",
    "representante_legal_documento",
    "representante_legal_desde",
    "numero_formulario_rut",
    "codigo_postal",
    "telefono_alterno",
    "ciiu_principal",
    "ciiu_secundario",
    "otras_actividades_ciiu",
    "responsable_iva",
    "gran_contribuyente",
    "autoretenedor",
    "es_retenedor",
)


class _LogoUrlMixin:
    def get_logo(self, obj) -> str | None:
        if not obj.logo:
            return None
        request = self.context.get("request")
        return request.build_absolute_uri(obj.logo.url) if request else obj.logo.url


class EmpresaListSerializer(serializers.ModelSerializer):
    class Meta:
        model = Empresa
        fields = EMPRESA_FIELDS
        read_only_fields = fields


class EmpresaHeaderSerializer(_LogoUrlMixin, serializers.ModelSerializer):
    """Encabezado de documentos (cotizaciones): id, razon_social, nit, logo."""

    logo = serializers.SerializerMethodField()

    class Meta:
        model = Empresa
        fields = ("id", "razon_social", "nit", "logo")
        read_only_fields = fields


class EmpresaDetailSerializer(_LogoUrlMixin, serializers.ModelSerializer):
    logo = serializers.SerializerMethodField()

    class Meta:
        model = Empresa
        fields = (
            *EMPRESA_FIELDS,
            "logo",
            "website",
            *CAMPOS_RUT,
            "datos_rut",
            "rut_verificado_en",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "created_at", "updated_at", "datos_rut", "rut_verificado_en")


class DesdeRutEmpresaSerializer(serializers.Serializer):
    """Entrada de POST /empresas/desde-rut/: el resultado del RUT Digest (revisado) y opciones."""

    datos = serializers.JSONField(
        help_text="Resultado normalizado del RUT (esquema 1.0), ya revisado"
    )
    archivo_rut_uuid = serializers.UUIDField(
        required=False,
        allow_null=True,
        help_text="PDF del RUT guardado al leerlo (respuesta del digest); se vincula al registro para soporte",
    )
    sobrescribir = serializers.BooleanField(
        default=False,
        help_text="Si la empresa ya esta configurada, actualizarla en lugar de responder 409",
    )
    ajustes = serializers.DictField(
        required=False,
        help_text="Correcciones del usuario a campos de la empresa (direccion, email, regimen_tributario...)",
    )
    sincronizar = serializers.BooleanField(
        default=True,
        help_text="Lanzar la sincronizacion posterior (sede principal, catalogos contables, auditoria de facturas)",
    )

    def validate_datos(self, value):
        if not isinstance(value, dict):
            raise serializers.ValidationError("datos debe ser el objeto JSON del RUT")
        return value


class EmpresaUpsertSerializer(
    ResponsabilidadesRutValidacionMixin,
    CamposRutValidacionMixin,
    NormalizationMixin,
    serializers.ModelSerializer,
):
    """Entrada para crear/actualizar la empresa singleton."""

    class Meta:
        model = Empresa
        fields = (
            "razon_social",
            "nit",
            "dv",
            "direccion",
            "ciudad",
            "departamento",
            "telefono",
            "email",
            "email_contacto",
            "activa",
            "regimen_tributario",
            "logo",
            "website",
            "moneda",
            *CAMPOS_RUT,
        )
        extra_kwargs = {
            "razon_social": {"required": True},
            "nit": {"required": True},
            "dv": {"required": False, "allow_blank": True, "allow_null": True},
            "direccion": {"required": False, "allow_blank": True},
            "ciudad": {"required": False, "allow_blank": True},
            "departamento": {"required": False, "allow_blank": True},
            "telefono": {"required": False, "allow_blank": True},
            "email": {"required": False, "allow_blank": True},
            "email_contacto": {"required": False, "allow_blank": True},
            "activa": {"required": False},
            "regimen_tributario": {"required": False, "allow_blank": True},
            "logo": {"required": False, "allow_null": True},
            "website": {"required": False, "allow_blank": True},
            "moneda": {"required": False, "allow_blank": True},
            **{
                c: {"required": False}
                for c in CAMPOS_RUT
                if c
                not in ("responsable_iva", "gran_contribuyente", "autoretenedor", "es_retenedor")
            },
        }

    def validate_tipo_persona(self, value):
        if value and value not in ("JURIDICA", "NATURAL"):
            raise serializers.ValidationError("El tipo de persona es JURIDICA o NATURAL.")
        return value

    def validate_nit(self, value):
        nit_limpio = re.sub(r"[\s.\-]", "", str(value or ""))
        if not nit_limpio:
            raise serializers.ValidationError("El NIT es obligatorio")
        if not nit_limpio.isdigit():
            raise serializers.ValidationError("El NIT debe contener solo numeros")
        if not 8 <= len(nit_limpio) <= 10:
            raise serializers.ValidationError("El NIT debe tener entre 8 y 10 digitos")
        return nit_limpio

    def validate_dv(self, value):
        if value:
            dv_str = str(value).strip()
            if len(dv_str) > 2 or not dv_str.isdigit():
                raise serializers.ValidationError("El DV debe ser numerico (maximo 2 digitos)")
            return dv_str
        return value

    def validate_email_contacto(self, value):
        return value.lower().strip() if value else value

    def validate(self, attrs):
        return self.normalize_data(attrs)


class SedeListSerializer(serializers.ModelSerializer):
    class Meta:
        model = Sede
        fields = (
            "id",
            "uuid",
            "nombre",
            "direccion",
            "telefono",
            "encargado_nombre",
            "codigo_municipio",
            "municipio",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields


class SedeDetailSerializer(SedeListSerializer):
    class Meta(SedeListSerializer.Meta):
        read_only_fields = ("id", "uuid", "created_at", "updated_at")


class SedeUpsertSerializer(serializers.ModelSerializer):
    class Meta:
        model = Sede
        fields = (
            "nombre",
            "direccion",
            "telefono",
            "encargado_nombre",
            "codigo_municipio",
            "municipio",
        )
        extra_kwargs = {
            "nombre": {"required": True, "validators": []},
            "direccion": {"required": False, "allow_blank": True},
            "telefono": {"required": False, "allow_blank": True},
            "encargado_nombre": {"required": False, "allow_blank": True},
            "codigo_municipio": {"required": False, "allow_blank": True},
            "municipio": {"required": False, "allow_blank": True},
        }

    def validate_nombre(self, value):
        if not value or not value.strip():
            raise serializers.ValidationError("El nombre de la sede es obligatorio.")
        return value.strip()

    def validate_codigo_municipio(self, value):
        value = (value or "").strip()
        if value and not (len(value) == 5 and value.isdigit()):
            raise serializers.ValidationError(
                "Codigo DANE del municipio: 5 digitos (p. ej. 25175 Chia)."
            )
        return value

    def validate(self, attrs):
        # Un codigo sin nombre (o al reves) no es una fuente confiable: se piden los dos juntos.
        if "codigo_municipio" in attrs or "municipio" in attrs:
            codigo = attrs.get("codigo_municipio", getattr(self.instance, "codigo_municipio", ""))
            nombre = (attrs.get("municipio", getattr(self.instance, "municipio", "")) or "").strip()
            if bool(codigo) != bool(nombre):
                raise serializers.ValidationError(
                    {"municipio": "Registre el codigo DANE y el nombre del municipio juntos."}
                )
            if "municipio" in attrs:
                attrs["municipio"] = nombre
        return attrs


class AreaListSerializer(serializers.ModelSerializer):
    sede_nombre = serializers.CharField(source="sede.nombre", read_only=True)
    sede_uuid = serializers.UUIDField(source="sede.uuid", read_only=True)

    class Meta:
        model = Area
        fields = (
            "id",
            "uuid",
            "sede",
            "sede_uuid",
            "sede_nombre",
            "nombre",
            "codigo_funcionamiento",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields


class AreaDetailSerializer(AreaListSerializer):
    class Meta(AreaListSerializer.Meta):
        read_only_fields = ("id", "uuid", "created_at", "updated_at")


class AreaUpsertSerializer(serializers.ModelSerializer):
    # Acepta UUID (patron SINTEL) o PK entero (compatibilidad).
    sede = UUIDOrPKRelatedField(
        queryset=Sede.objects.all(),
        required=True,
        help_text="UUID de la sede a la que pertenece el area",
    )

    class Meta:
        model = Area
        fields = ("sede", "nombre", "codigo_funcionamiento")
        extra_kwargs = {
            "nombre": {"required": True},
            "codigo_funcionamiento": {"required": True},
        }
        # La unicidad (sede, nombre/codigo) la valida el servicio con mensajes propios.
        validators = []

    def validate_nombre(self, value):
        if not value or not value.strip():
            raise serializers.ValidationError("El nombre del area es obligatorio.")
        return value.strip()

    def validate_codigo_funcionamiento(self, value):
        if not value or not value.strip():
            raise serializers.ValidationError("El codigo de funcionamiento es obligatorio.")
        return value.strip()


# --- MailInboxConfig (buzones de correo) ---
# Las contrasenas son write-only: ningun serializer de lectura las incluye.

MAILINBOX_LIST_API_FIELDS = (
    "uuid",
    "nombre",
    "email_address",
    "provider",
    "imap_host",
    "imap_port",
    "imap_ssl",
    "is_active",
    "status",
    "created_at",
    "updated_at",
)


class MailInboxConfigListSerializer(serializers.ModelSerializer):
    status = serializers.SerializerMethodField()

    class Meta:
        model = MailInboxConfig
        fields = MAILINBOX_LIST_API_FIELDS
        read_only_fields = fields

    def get_status(self, obj) -> str:
        return "active" if obj.is_active else "inactive"


class MailInboxConfigDetailSerializer(MailInboxConfigListSerializer):
    username_display = serializers.SerializerMethodField()

    class Meta:
        model = MailInboxConfig
        fields = (
            *MAILINBOX_LIST_API_FIELDS,
            "imap_starttls",
            "imap_username",
            "imap_mailbox",
            "imap_mark_as_seen",
            "imap_move_processed_to",
            "imap_max_attachment_mb",
            "smtp_host",
            "smtp_port",
            "smtp_ssl",
            "smtp_starttls",
            "smtp_username",
            "username_display",
        )
        read_only_fields = fields

    def get_username_display(self, obj) -> str | None:
        """Usuario enmascarado (solo dominio) para listados y logs de UI."""
        username = obj.imap_username or obj.email_address
        if not username:
            return None
        if "@" in username:
            return f"***@{username.split('@')[1]}"
        return f"***{username[-4:]}" if len(username) > 4 else "***"


class MailInboxConfigUpsertSerializer(serializers.ModelSerializer):
    """Validacion de entrada; presets de Gmail y cifrado los aplica MailInboxConfigService."""

    imap_password = serializers.CharField(
        write_only=True,
        required=False,
        allow_blank=True,
        trim_whitespace=False,
        help_text="Contrasena o App Password IMAP. Obligatoria al crear; vacia = no cambiar.",
    )
    smtp_password = serializers.CharField(
        write_only=True,
        required=False,
        allow_blank=True,
        allow_null=True,
        trim_whitespace=False,
        help_text="Contrasena SMTP (opcional; por defecto se usa la IMAP). null = borrar.",
    )
    imap_port = serializers.IntegerField(
        required=False, allow_null=True, min_value=1, max_value=65535
    )
    smtp_port = serializers.IntegerField(
        required=False, allow_null=True, min_value=1, max_value=65535
    )
    imap_max_attachment_mb = serializers.IntegerField(
        required=False, allow_null=True, min_value=1, max_value=50
    )

    class Meta:
        model = MailInboxConfig
        fields = (
            "nombre",
            "email_address",
            "provider",
            "imap_host",
            "imap_port",
            "imap_ssl",
            "imap_starttls",
            "imap_username",
            "imap_password",
            "imap_mailbox",
            "imap_mark_as_seen",
            "imap_move_processed_to",
            "imap_max_attachment_mb",
            "smtp_host",
            "smtp_port",
            "smtp_ssl",
            "smtp_starttls",
            "smtp_username",
            "smtp_password",
            "is_active",
        )

    def validate_nombre(self, value):
        if not value or not value.strip():
            raise serializers.ValidationError("El nombre es obligatorio.")
        return value.strip()

    def validate(self, attrs):
        if self.instance is None and not attrs.get("imap_password"):
            raise serializers.ValidationError(
                {"imap_password": "La contrasena IMAP es obligatoria al crear una configuracion."}
            )
        # Un usuario/correo truncado (p. ej. "nombre@gmail" sin .com) nunca autentica y Gmail solo responde
        # "credenciales invalidas": se rechaza al guardar. Gmail exige la direccion completa; en otros
        # proveedores el usuario puede no ser un correo, pero si lleva "@" debe ser uno valido.
        provider = attrs.get("provider") or (self.instance.provider if self.instance else "custom")
        errores = {}
        if provider != MailInboxConfig.PROVIDER_GMAIL:  # Gmail se fuerza a SSL en el servicio
            ssl = attrs.get("imap_ssl", self.instance.imap_ssl if self.instance else True)
            starttls = attrs.get(
                "imap_starttls", self.instance.imap_starttls if self.instance else False
            )
            if not ssl and not starttls:
                errores["imap_ssl"] = (
                    "La conexion IMAP debe ir cifrada: active SSL o STARTTLS. "
                    "Sin cifrado la contrasena viaja en claro."
                )
        for campo in ("imap_username", "smtp_username", "email_address"):
            valor = (attrs.get(campo) or "").strip()
            if not valor:
                continue
            if provider == MailInboxConfig.PROVIDER_GMAIL or "@" in valor:
                try:
                    validate_email(valor)
                except DjangoValidationError:
                    errores[campo] = (
                        f"«{valor}» no es una direccion de correo valida. Escribala completa "
                        "(por ejemplo nombre@gmail.com)."
                    )
        if errores:
            raise serializers.ValidationError(errores)
        return attrs


class MailInboxConfigTestConnectionSerializer(serializers.Serializer):
    """Prueba de conexion sin persistir (formulario de alta)."""

    host = serializers.CharField(help_text="Servidor IMAP (ej: imap.gmail.com)")
    port = serializers.IntegerField(min_value=1, max_value=65535)
    protocol = serializers.ChoiceField(choices=["imap", "pop3"], default="imap")
    username = serializers.CharField()
    password = serializers.CharField(write_only=True, trim_whitespace=False)
    use_ssl = serializers.BooleanField()
    use_starttls = serializers.BooleanField(required=False, default=False)

    def validate(self, attrs):
        if attrs.get("use_ssl") and attrs.get("use_starttls"):
            raise serializers.ValidationError(
                {"use_starttls": "STARTTLS no se puede usar junto con SSL."}
            )
        if not attrs.get("use_ssl") and not attrs.get("use_starttls"):
            raise serializers.ValidationError(
                {"use_ssl": "La conexion IMAP debe ir cifrada: active SSL o STARTTLS."}
            )
        return attrs


class LiquidacionPeriodoParamsSerializer(serializers.Serializer):
    """Parametros de `liquidacion-periodo/`: rango del periodo y datos opcionales del contador.

    Si el rango es un bimestre, la respuesta trae `simple_bimestral` (F-2593 alineado); lo que no se informe se
    sugiere con su fuente (tarifa por tramo en UVT, tarifa ICA del ultimo F-2593, pension desde la nomina).
    """

    fecha_inicio = serializers.DateField()
    fecha_fin = serializers.DateField()
    tarifa_simple = serializers.DecimalField(
        max_digits=5, decimal_places=2, required=False, min_value=0, max_value=100
    )
    tarifa_ica_por_mil = serializers.DecimalField(
        max_digits=6, decimal_places=3, required=False, min_value=0, max_value=100
    )
    ingresos_no_constitutivos = serializers.DecimalField(
        max_digits=16, decimal_places=2, required=False, min_value=0
    )
    ingresos_excluidos_ica = serializers.DecimalField(
        max_digits=16, decimal_places=2, required=False, min_value=0
    )
    aportes_pension = serializers.DecimalField(
        max_digits=16, decimal_places=2, required=False, min_value=0
    )

    def validate(self, data):
        if data["fecha_inicio"] > data["fecha_fin"]:
            raise serializers.ValidationError(
                "La fecha de inicio no puede ser mayor a la fecha fin."
            )
        return data


def _pesos(requerido: bool = False) -> serializers.DecimalField:
    return serializers.DecimalField(
        max_digits=16, decimal_places=2, required=requerido, min_value=0
    )


class BorradorF2593ParamsSerializer(serializers.Serializer):
    """Parametros de `borrador-f2593/`. Lo que no se informa se sugiere con su fuente (la tarifa del Simple por el
    tramo de ingresos en UVT, observado en los F-2593 presentados) y lo confirma el contador."""

    anio = serializers.IntegerField(min_value=2019, max_value=2100)
    bimestre = serializers.IntegerField(min_value=1, max_value=6)
    tarifa_simple = serializers.DecimalField(
        max_digits=5, decimal_places=2, required=False, min_value=0, max_value=100
    )
    tarifa_ica_por_mil = serializers.DecimalField(
        max_digits=6, decimal_places=3, required=False, min_value=0, max_value=100
    )
    componente_ica = _pesos()
    ingresos_no_constitutivos = _pesos()
    ingresos_excluidos_ica = _pesos()
    aportes_pension = _pesos()
    saldo_favor_simple_anio_anterior = _pesos()
    saldo_favor_iva_anio_anterior = _pesos()
    iva_descontable = _pesos()
    tarifas_ica = serializers.CharField(
        required=False,
        help_text=(
            "Simulacion sin guardar (plan DIAN 3.2): tarifas ICA por municipio, codigo DANE:tarifa por mil separados "
            "por coma, p. ej. 25175:7,25754:9.5. Mandan sobre los datos del contador registrados."
        ),
    )

    def validate_tarifas_ica(self, value):
        tarifas = {}
        for par in [p.strip() for p in value.split(",") if p.strip()]:
            cod, _, tarifa = par.partition(":")
            cod = cod.strip()
            if not (len(cod) == 5 and cod.isdigit()):
                raise serializers.ValidationError(f"Codigo DANE invalido: {cod}.")
            try:
                t = Decimal(tarifa.strip())
            except Exception as exc:
                raise serializers.ValidationError(f"Tarifa invalida para {cod}.") from exc
            if not Decimal("0") <= t <= Decimal("50"):
                raise serializers.ValidationError(f"Tarifa por mil fuera de rango para {cod}.")
            tarifas[cod] = t
        return tarifas


class BorradorF350ParamsSerializer(serializers.Serializer):
    """Parametros de `borrador-f350/`: el mes a declarar (AAAA-MM)."""

    periodo = serializers.RegexField(
        r"^\d{4}-(0[1-9]|1[0-2])$",
        error_messages={"invalid": "El periodo va como AAAA-MM."},
    )
