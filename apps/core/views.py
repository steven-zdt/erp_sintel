import logging

from django.contrib.auth.mixins import LoginRequiredMixin
from django.db import connection
from django.http import JsonResponse
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET
from django.views.generic import TemplateView

logger = logging.getLogger(__name__)


@require_GET
def health(request):
    """Liveness + conectividad a BD. Sin autenticacion (usado por Docker/Nginx)."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
        db_ok = True
    except Exception:
        logger.exception("health: la base de datos no responde")
        db_ok = False
    return JsonResponse(
        {"status": "ok" if db_ok else "degraded", "database": db_ok},
        status=200 if db_ok else 503,
    )


@method_decorator(ensure_csrf_cookie, name="dispatch")
class WorkspaceView(LoginRequiredMixin, TemplateView):
    """
    Shell principal del ERP. Cada modulo se incluye como pestana y carga sus
    datos via API/HTMX. ensure_csrf_cookie garantiza la cookie csrftoken
    para las mutaciones con SessionAuthentication.
    """

    template_name = "core/workspace.html"
