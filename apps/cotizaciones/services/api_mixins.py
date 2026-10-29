"""
API Mixins para Cotizaciones - Inyeccion de servicios en ViewSets (v3.10.1).

SINTEL v3.10.1: Arquitectura Service Layer Modular.
- Hereda de BaseServiceMixin (canonical, consolidado)
- Mantiene solo métodos service_* específicos de Cotizaciones
"""

from apps.core.api.mixins import BaseServiceMixin

from .business_service import CotizacionService
from .crud_service import CotizacionCRUDService

# Re-exports desde servicios modulares
from .selectors import CotizacionSelector

# Configuracion se importa directamente en __init__.py desde el modulo configuracion


class CotizacionServiceMixin(BaseServiceMixin):
    selector_class = CotizacionSelector
    business_service_class = CotizacionService
    crud_service_class = CotizacionCRUDService

    def get_qs_list(self):
        search = self.request.query_params.get("search") if hasattr(self, "request") else None
        estado = self.request.query_params.get("estado") if hasattr(self, "request") else None
        cliente = self.request.query_params.get("cliente") if hasattr(self, "request") else None

        return self.selector_class.get_list(
            search=search,
            estado=estado,
            cliente=cliente,
        )

    def get_qs_detail(self):
        return self.selector_class.get_detail(None)

    def service_crear_cotizacion(self, serializer):
        return self.business_service_class.crear_preforma(
            datos=serializer.validated_data, gobernar=True
        )

    def service_actualizar_cotizacion(self, instance, serializer):
        return self.business_service_class.actualizar_cotizacion(
            instance=instance,
            datos=serializer.validated_data,
        )

    def service_eliminar_cotizacion(self, instance):
        return self.business_service_class.eliminar_cotizacion(instance)
