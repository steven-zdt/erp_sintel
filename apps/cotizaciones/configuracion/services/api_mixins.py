"""
API Mixins for ConfiguracionCotizacion (v3.10.1).

SINTEL v3.10.1: Arquitectura Service Layer Modular.
- Hereda de BaseServiceMixin (canonical, consolidado)
- Mantiene solo métodos service_* específicos de ConfiguracionCotizacion
"""

from apps.core.api.mixins import BaseServiceMixin

from .business_service import ConfiguracionBusinessService
from .selectors import ConfiguracionSelector


class ConfiguracionServiceMixin(BaseServiceMixin):
    selector_class = ConfiguracionSelector
    business_service_class = ConfiguracionBusinessService

    def get_qs_list(self):
        return self.selector_class.get_list()

    def get_qs_detail(self):
        return self.selector_class.get_list()

    def service_crear_configuracion(self, serializer):
        """Crea configuracion usando business service."""
        return self.business_service_class.crear_configuracion(
            datos=serializer.validated_data,
        )

    def service_actualizar_configuracion(self, instance, serializer):
        """Actualiza configuracion usando business service."""
        return self.business_service_class.actualizar_configuracion(
            instance,
            serializer.validated_data,
        )

    def service_eliminar_configuracion(self, instance):
        """Elimina configuracion usando business service."""
        return self.business_service_class.eliminar_configuracion(instance)
