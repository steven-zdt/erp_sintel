"""
Choices locales para el regimen tributario de la empresa.

Una sola fuente: `Empresa.REGIMEN`, el mismo vocabulario que Cliente y Proveedor (ORDINARIO/SIMPLE/NO_RESP).
"""


def get_regimen_choices():
    """Retorna lista de tuplas (value, label) para el regimen tributario."""
    from apps.empresa.models import Empresa

    return list(Empresa.REGIMEN)


def get_regimen_by_codigo(codigo: str):
    """Nombre del regimen dado su codigo (ej: 'ORDINARIO'), o None si no existe."""
    return dict(get_regimen_choices()).get(codigo)
