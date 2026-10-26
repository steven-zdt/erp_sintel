"""Enlace "Ver RUT" de las fichas: el PDF guardado al leer el RUT (solo ADMIN y OPERADOR)."""

from django import template
from django.urls import reverse

from apps.core.api.permissions import get_rol
from apps.core.rut_archivos import ultimo_pdf

register = template.Library()


@register.simple_tag(takes_context=True)
def rut_pdf(context, tipo, entidad_ref):
    """Devuelve {"url", "fecha"} del ultimo PDF vinculado a la entidad, o None (sin PDF o sin permiso)."""
    request = context.get("request")
    if request is None or get_rol(request.user) not in ("ADMIN", "OPERADOR"):
        return None
    archivo = ultimo_pdf(tipo, entidad_ref)
    if archivo is None:
        return None
    return {
        "url": reverse("v1:rut-archivo-descarga", args=[archivo.uuid]),
        "fecha": archivo.vinculado_en or archivo.created_at,
    }
