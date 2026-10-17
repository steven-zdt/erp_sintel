"""
Serializers de la app empresa.

Contrato canonico de datos empresariales: las demas apps lo consumen via API
o via apps.empresa.services (get_empresa_emisor_data).
"""

import re

from rest_framework import serializers

from apps.core.api.utils import NormalizationMixin, UUIDOrPKRelatedField
from apps.empresa.models import Area, Empresa, Sede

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
        fields = (*EMPRESA_FIELDS, "logo", "website", "created_at", "updated_at")
        read_only_fields = ("id", "created_at", "updated_at")


class EmpresaUpsertSerializer(NormalizationMixin, serializers.ModelSerializer):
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
        }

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
        fields = ("nombre", "direccion", "telefono", "encargado_nombre")
        extra_kwargs = {
            "nombre": {"required": True, "validators": []},
            "direccion": {"required": False, "allow_blank": True},
            "telefono": {"required": False, "allow_blank": True},
            "encargado_nombre": {"required": False, "allow_blank": True},
        }

    def validate_nombre(self, value):
        if not value or not value.strip():
            raise serializers.ValidationError("El nombre de la sede es obligatorio.")
        return value.strip()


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
