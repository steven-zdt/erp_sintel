"""
Renderers compartidos de la API.

- SafeTemplateHTMLRenderer: TemplateHTMLRenderer que renderiza un partial de
  error cuando una accion HTML (offcanvas/HTMX) responde 4xx/5xx con un dict
  y sin `template_name`. Con el renderer de DRF esas respuestas acababan en
  ImproperlyConfigured -> 500 (bug heredado del CRM).
"""

from django.core.exceptions import ImproperlyConfigured
from rest_framework.renderers import TemplateHTMLRenderer

ERROR_TEMPLATE = "core/partials/api_error.html"


class SafeTemplateHTMLRenderer(TemplateHTMLRenderer):
    def get_template_names(self, response, view):
        try:
            return super().get_template_names(response, view)
        except ImproperlyConfigured:
            if response.status_code >= 400:
                return [ERROR_TEMPLATE]
            raise
