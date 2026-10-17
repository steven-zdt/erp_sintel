"""
Selectores para Dashboard v3.5 - Zero Waste Queries.
"""

from apps.empresa.models import Empresa


class DashboardSelector:
    """Selector para datos del dashboard."""

    @staticmethod
    def get_empresa_summary():
        """Datos basicos de la empresa (singleton) para el encabezado."""
        return (
            Empresa.objects.filter(singleton_key=1)
            .only("id", "razon_social", "nit", "dv", "regimen_tributario")
            .first()
        )
