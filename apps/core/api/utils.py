"""
Utilidades compartidas de la API.

- render_template_safe(): wrapper robusto para SafeTemplateHTMLRenderer.
- NormalizationMixin: normalizacion y validacion de entrada en serializers.
"""

import logging
import re
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.template.exceptions import TemplateDoesNotExist
from django.template.loader import get_template
from rest_framework import serializers, status
from rest_framework.response import Response

logger = logging.getLogger(__name__)

CAMPOS_MAYUSCULA = ("codigo", "referencia", "marca", "unidad", "numero_documento", "nit")
CAMPOS_DECIMALES = (
    "precio",
    "precio_venta",
    "costo_promedio",
    "monto",
    "cantidad",
    "valor",
    "total",
    "base_imponible",
    "impuesto",
)
CAMPOS_BOOLEANOS = ("activo", "is_principal", "is_default", "retenido", "facturado")


def render_template_safe(context, template_name, request=None):
    """Renderiza `template_name` via SafeTemplateHTMLRenderer o responde JSON de error."""
    try:
        try:
            get_template(template_name)
        except TemplateDoesNotExist:
            logger.error("[render_template_safe] Template no encontrada: %s", template_name)
            return Response(
                {
                    "error": "template_not_found",
                    "message": f"Template no encontrada: {template_name}",
                    "detail": "El fichero de interfaz no esta disponible. Contacte al administrador.",
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
                content_type="application/json",
            )
        return Response(context, template_name=template_name)

    except OSError as e:
        logger.error("[render_template_safe] Error de lectura (%s): %s", type(e).__name__, e)
        return Response(
            {
                "error": "template_read_error",
                "message": "No se pudo leer la plantilla de interfaz",
            },
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content_type="application/json",
        )
    except Exception as e:
        logger.critical("[render_template_safe] Error inesperado: %s", e, exc_info=True)
        return Response(
            {
                "error": "unexpected_error",
                "message": "Error inesperado al renderizar plantilla",
                "detail": str(e) if settings.DEBUG else "Contacte al administrador",
            },
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content_type="application/json",
        )


class NormalizationMixin:
    """
    Normalizacion de entrada para serializers.

    Uso:
        class MiSerializer(NormalizationMixin, serializers.ModelSerializer):
            def validate(self, attrs):
                attrs = self.normalize_data(attrs)
                return attrs
    """

    def normalize_data(self, attrs):
        for key, value in attrs.items():
            if isinstance(value, str):
                value = re.sub(r"\s+", " ", value.strip())
                if key in CAMPOS_MAYUSCULA:
                    value = value.upper()
                attrs[key] = value

            elif key in CAMPOS_DECIMALES:
                if value is not None:
                    try:
                        decimal_val = Decimal(str(value)).quantize(Decimal("0.01"))
                    except InvalidOperation, ValueError, TypeError:
                        raise serializers.ValidationError(
                            f"{key} debe ser un numero valido (recibido: {value})"
                        ) from None
                    if decimal_val < 0:
                        raise serializers.ValidationError(f"{key} no puede ser negativo")
                    attrs[key] = decimal_val

            elif key in CAMPOS_BOOLEANOS and value is not None:
                attrs[key] = bool(value)

        return attrs

    def validate_foreign_key(self, fk_value, model_class, field_name):
        """Resuelve una FK (instancia o PK) y valida que exista."""
        if isinstance(fk_value, model_class):
            return fk_value
        try:
            return model_class.objects.get(pk=fk_value)
        except model_class.DoesNotExist:
            raise serializers.ValidationError(
                {field_name: [f"{model_class.__name__} con ID {fk_value} no existe"]}
            ) from None
        except ValueError, TypeError:
            raise serializers.ValidationError(
                {field_name: [f"ID invalido para {model_class.__name__} (recibido: {fk_value})"]}
            ) from None

    def normalize_document_number(self, document_number):
        """Quita espacios, guiones y puntos; exige alfanumerico."""
        if not document_number:
            return None
        normalized = re.sub(r"[\s\-\.]", "", str(document_number).upper())
        if not normalized.isalnum():
            raise serializers.ValidationError("Numero de documento contiene caracteres invalidos")
        return normalized

    def normalize_phone(self, phone_number):
        """Quita separadores; exige digitos (con + inicial opcional)."""
        if not phone_number:
            return None
        normalized = re.sub(r"[\s\-\(\)\.]+", "", str(phone_number))
        if not re.match(r"^\+?[\d\*\#]+$", normalized):
            raise serializers.ValidationError("Numero telefonico contiene caracteres invalidos")
        return normalized


class UUIDOrPKRelatedField(serializers.PrimaryKeyRelatedField):
    """Acepta UUID publico o PK entero para FKs en formularios."""

    def to_internal_value(self, data):
        if data in (None, ""):
            if self.allow_null:
                return None
            self.fail("required")
        data_str = str(data).strip()
        if not data_str.isdigit():
            queryset = self.get_queryset()
            try:
                return queryset.get(uuid=data_str)
            except TypeError, ValueError, queryset.model.DoesNotExist:
                self.fail("does_not_exist", pk_value=data)
        return super().to_internal_value(data)
