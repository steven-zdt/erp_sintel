"""
API Mixins para Contabilidad - Inyección de servicios en ViewSets (v3.10.1).

SINTEL v3.10.1: Arquitectura Service Layer Modular.
- Hereda de BaseServiceMixin (canonical, consolidado)
- Mantiene solo métodos service_* específicos de Contabilidad
"""

from apps.contabilidad.services.business_service import (
    ContabilidadBusinessService,
)
from apps.contabilidad.services.crud_service import (
    ContabilidadCRUDService,
)
from apps.contabilidad.services.selectors import (
    AsientoSelector,
    CuentaSelector,
    MovimientoSelector,
    PeriodoSelector,
)
from apps.core.api.mixins import BaseServiceMixin


class CuentaServiceMixin(BaseServiceMixin):
    """
    Service mixin para CuentaContable ViewSet.
    Hereda de BaseServiceMixin para get_qs_list(), get_qs_detail(), etc.
    """

    selector_class = CuentaSelector
    business_service_class = ContabilidadBusinessService
    crud_service_class = ContabilidadCRUDService

    def get_qs_list(self):
        """Sobrescribe para agregar parámetro tipo."""
        search = self.request.query_params.get("search") if hasattr(self, "request") else None
        tipo = self.request.query_params.get("tipo") if hasattr(self, "request") else None
        return self.selector_class.get_list(search=search, tipo=tipo)


class AsientoServiceMixin(BaseServiceMixin):
    """
    Service mixin para AsientoContable ViewSet.
    Hereda de BaseServiceMixin para get_qs_list(), get_qs_detail(), etc.
    """

    selector_class = AsientoSelector
    business_service_class = ContabilidadBusinessService
    crud_service_class = ContabilidadCRUDService

    def get_qs_list(self):
        """Sobrescribe para agregar parámetro estado."""
        search = self.request.query_params.get("search") if hasattr(self, "request") else None
        estado = self.request.query_params.get("estado") if hasattr(self, "request") else None
        return self.selector_class.get_list(search=search, estado=estado)

    def service_crear_asiento(self, serializer):
        """Crea asiento usando business service."""
        return self.business_service_class.crear_asiento(data=serializer.validated_data)


class PeriodoServiceMixin(BaseServiceMixin):
    """
    Service mixin para PeriodoContable ViewSet.
    Hereda de BaseServiceMixin para get_qs_list(), get_qs_detail(), etc.
    """

    selector_class = PeriodoSelector
    business_service_class = ContabilidadBusinessService
    crud_service_class = ContabilidadCRUDService


class MovimientoServiceMixin(BaseServiceMixin):
    """
    Service mixin para MovimientoContable ViewSet.
    Hereda de BaseServiceMixin para get_qs_list(), get_qs_detail(), etc.
    """

    selector_class = MovimientoSelector
    crud_service_class = ContabilidadCRUDService

    def get_qs_list(self):
        """Sobrescribe para agregar parámetro asiento."""
        asiento_id = self.request.query_params.get("asiento") if hasattr(self, "request") else None
        return self.selector_class.get_list(asiento_id=asiento_id)
