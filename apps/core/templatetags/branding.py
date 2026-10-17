"""
Templatetags de branding (datos de la Empresa singleton).

    {% load branding %}
    {% branding_header %}  {% branding_name %}  {% branding_logo %}  {% branding_website %}

El resultado se cachea en el request para no repetir la consulta.
"""

from django import template

from apps.core.branding import NOMBRE_POR_DEFECTO, get_branding

register = template.Library()


def _branding(context) -> dict:
    request = context.get("request")
    if request is None:
        return get_branding()
    if not hasattr(request, "_sintel_branding"):
        request._sintel_branding = get_branding()
    return request._sintel_branding


@register.inclusion_tag("partials/_branding_header.html", takes_context=True)
def branding_header(context):
    return {"branding": _branding(context)}


@register.simple_tag(takes_context=True)
def branding_name(context):
    return _branding(context).get("nombre") or NOMBRE_POR_DEFECTO


@register.simple_tag(takes_context=True)
def branding_logo(context):
    return _branding(context).get("logo_url")


@register.simple_tag(takes_context=True)
def branding_website(context):
    return _branding(context).get("website")
