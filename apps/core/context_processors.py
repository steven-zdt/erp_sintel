"""
Context processors globales del ERP (ver TEMPLATES en config/settings/base.py).
"""

from django.apps import apps
from django.conf import settings


def _modulos_instalados() -> frozenset[str]:
    modulos = {config.label for config in apps.get_app_configs()}
    # services.maildigester no es una app: se habilita por setting.
    if getattr(settings, "MAILDIGESTER_ENABLED", False):
        modulos.add("maildigester")
    return frozenset(modulos)


def erp(request):
    """
    - modulos: labels de apps instaladas (+ "maildigester" si MAILDIGESTER_ENABLED);
      workspace.html muestra solo las pestanas de modulos ya migrados
      (`{% if "clientes" in modulos %}`).
    - empresa_actual: Empresa singleton (o None) para el header.
    """
    from apps.core.tipos_suministro import TIPOS_SUMINISTRO

    # Catalogo unico de tipos de suministro (filtros y formularios de Proveedores, Compras y Proyectos).
    contexto = {"modulos": _modulos_instalados(), "tipos_suministro_choices": TIPOS_SUMINISTRO}
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated:
        from apps.core import ejercicios
        from apps.empresa.models import Empresa

        contexto["ejercicio_actual"] = ejercicios.ejercicio_de_request(request)
        contexto["empresa_actual"] = (
            Empresa.objects.filter(singleton_key=1).only("id", "razon_social").first()
        )
    return contexto
