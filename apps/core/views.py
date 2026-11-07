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


# --- Periodo de trabajo (ejercicio) ------------------------------------------------------------
from django.contrib import messages  # noqa: E402
from django.contrib.auth.decorators import login_required  # noqa: E402
from django.core.exceptions import ValidationError as DjangoValidationError  # noqa: E402
from django.shortcuts import redirect, render  # noqa: E402
from django.utils.http import url_has_allowed_host_and_scheme  # noqa: E402
from django.views.decorators.http import require_http_methods, require_POST  # noqa: E402


def _destino_seguro(request, valor: str) -> str:
    if valor and url_has_allowed_host_and_scheme(
        valor, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return valor
    return "/"


def _es_admin(user) -> bool:
    return bool(user.is_superuser or getattr(user, "rol", None) == "ADMIN")


@login_required
@require_http_methods(["GET", "POST"])
def seleccionar_ejercicio(request):
    from . import ejercicios

    destino = _destino_seguro(request, request.POST.get("next") or request.GET.get("next", ""))
    if request.method == "POST":
        elegido = ejercicios._por_ref(request.POST.get("ejercicio"))
        if elegido:
            ejercicios.elegir_en_sesion(request, elegido)
            return redirect(destino)
        messages.error(request, "Seleccione un periodo de trabajo valido.")
    return render(
        request,
        "core/seleccionar_ejercicio.html",
        {
            "ejercicios": ejercicios.listar_ejercicios(),
            "sugerido": ejercicios.ejercicio_de_hoy(),
            "next": destino,
            "puede_crear": _es_admin(request.user),
            "tratamientos": ejercicios.Ejercicio.Tratamiento.choices,
        },
    )


@login_required
@require_POST
def crear_ejercicio_web(request):
    from apps.perfil.services import PerfilCRUDService

    from . import ejercicios

    if not _es_admin(request.user):
        messages.error(request, "Solo un administrador puede crear periodos de trabajo.")
        return redirect("seleccionar-ejercicio")
    try:
        nuevo = ejercicios.crear_ejercicio(
            anio=int(request.POST.get("anio", "")),
            tratamiento_contable=request.POST.get("tratamiento_contable", ""),
            observaciones=request.POST.get("observaciones", ""),
            perfil=PerfilCRUDService.perfil_de(request.user),
        )
        messages.success(request, f"Periodo de trabajo {nuevo.anio} creado.")
    except (DjangoValidationError, ValueError) as exc:
        detalle = getattr(exc, "message_dict", None)
        texto = (
            "; ".join(m for ms in detalle.values() for m in ms) if detalle else "Datos invalidos."
        )
        messages.error(request, texto)
    return redirect("seleccionar-ejercicio")
