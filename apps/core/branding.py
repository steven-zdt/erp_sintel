"""
Branding de la empresa para templates.

Politica: ningun nombre ni logo de empresa hardcodeado; todo sale del
singleton apps.empresa.Empresa, con un fallback neutro si aun no existe.
"""

NOMBRE_POR_DEFECTO = "Sistema de Gestion"


def get_branding() -> dict[str, str | None]:
    from apps.empresa.models import Empresa

    branding = {"nombre": NOMBRE_POR_DEFECTO, "logo_url": None, "website": None, "moneda": "COP"}
    empresa = (
        Empresa.objects.filter(singleton_key=1)
        .only("razon_social", "logo", "website", "moneda")
        .first()
    )
    if empresa:
        branding["nombre"] = empresa.razon_social or NOMBRE_POR_DEFECTO
        branding["logo_url"] = empresa.logo.url if empresa.logo else None
        branding["website"] = empresa.website or None
        branding["moneda"] = empresa.moneda or "COP"
    return branding
