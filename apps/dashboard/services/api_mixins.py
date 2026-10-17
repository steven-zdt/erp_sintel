"""
API Mixins para Dashboard - Inyección de servicios en ViewSets.
"""

from apps.dashboard.services.business_service import DashboardBusinessService
from apps.dashboard.services.selectors import DashboardSelector


class DashboardServiceMixin:
    """Service mixin para Dashboard ViewSet."""

    selector_class = DashboardSelector
    business_service_class = DashboardBusinessService

    def service_obtener_metricas(self):
        return self.business_service_class.obtener_metricas_consolidadas()

    def service_invalidar_cache(self):
        return self.business_service_class.invalidar_cache()

    def service_kpis_por_sede(self, fecha_inicio=None, fecha_fin=None):
        return self.business_service_class.obtener_kpis_por_sede(
            fecha_inicio=fecha_inicio, fecha_fin=fecha_fin
        )
