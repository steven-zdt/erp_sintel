"""
Context processors globales del ERP (ver TEMPLATES en config/settings/base.py).
"""

from django.apps import apps


def _modulos_instalados() -> frozenset[str]:
    return frozenset(config.label for config in apps.get_app_configs())


def erp(request):
    """
    - modulos: labels de apps instaladas; workspace.html muestra solo las
      pestanas de modulos ya migrados (`{% if "clientes" in modulos %}`).
    - empresa_actual: Empresa singleton (o None) para el header.
    """
    contexto = {"modulos": _modulos_instalados()}
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated:
        from apps.empresa.models import Empresa

        contexto["empresa_actual"] = (
            Empresa.objects.filter(singleton_key=1).only("id", "razon_social").first()
        )
    return contexto
