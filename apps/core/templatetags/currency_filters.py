"""
Filtros personalizados para formateo de moneda COP.

# WARNING: v2.40: Filtros para formatear valores monetarios en formato colombiano
con separadores de miles y símbolo de peso.

Convención colombiana (decisión del usuario, 2026-10-21): punto de miles y coma
decimal ("$1.000.000,50"), misma forma que el lado JS (`toLocaleString('es-CO')`).
La lógica vive en `apps/core/formatting.py`.
"""

import re
from decimal import Decimal, InvalidOperation

from django import template

from apps.core.formatting import formatear_cop, formatear_numero_cop

register = template.Library()


@register.filter(name="currency_cop")
def currency_cop(value):
    """
    Formatea un valor numérico como moneda colombiana (COP).

    Ejemplo:
        {{ 1000000|currency_cop }}  -> $1.000.000,00

    Args:
        value: Valor numérico (int, float, Decimal, str)

    Returns:
        str: Valor formateado como moneda COP
    """
    if value is None:
        return formatear_cop(0)

    try:
        if isinstance(value, str):
            # Limpiar caracteres no numéricos excepto punto y coma
            value = re.sub(r"[^\d.,-]", "", value)
            value = value.replace(",", ".")

        return formatear_cop(Decimal(str(value)))
    except ValueError, TypeError, AttributeError, InvalidOperation:
        return formatear_cop(0)


@register.filter(name="format_cop")
def format_cop(value):
    """
    Formatea un valor como numero COP sin simbolo $ ni decimales.
    Para usar dentro de input-group donde el $ ya esta en el span.

    Ejemplo:
        {{ 1300000.50|format_cop }}  -> 1.300.001
    """
    if value is None:
        return "0"
    try:
        if isinstance(value, str):
            value = re.sub(r"[^\d.,-]", "", value)
            value = value.replace(",", ".")
        int_val = int(round(float(Decimal(str(value)))))
        return formatear_numero_cop(int_val, 0)
    except ValueError, TypeError, AttributeError, InvalidOperation:
        return "0"


@register.filter(name="sanitize_text")
def sanitize_text(value):
    """
    Sanitiza texto para evitar caracteres especiales problemáticos.

    Elimina o escapa caracteres problemáticos:
    - Caracteres de control (excepto \n, \r, \t)
    - Caracteres Unicode problemáticos

    Args:
        value: Texto a sanitizar

    Returns:
        str: Texto sanitizado
    """
    if not value:
        return ""

    try:
        # Convertir a string
        text = str(value)

        # Eliminar caracteres de control excepto saltos de línea y tabulaciones
        text = re.sub(r"[\x00-\x08\x0B\x0C\x0E-\x1F\x7F]", "", text)

        # Normalizar espacios múltiples
        text = re.sub(r"\s+", " ", text)

        # Escapar caracteres HTML problemáticos
        text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

        return text.strip()
    except TypeError, AttributeError:
        return ""
