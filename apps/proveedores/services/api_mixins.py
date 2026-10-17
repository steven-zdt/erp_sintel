"""
API Mixins para Proveedores - Inyección de servicios en ViewSets (v3.10.1).

SINTEL v3.10.1: Arquitectura Service Layer Modular.
- Hereda de BaseServiceMixin (canonical, consolidado)
- Mantiene properties y service_* methods específicos de Proveedores
"""

from apps.core.api.mixins import BaseServiceMixin
from apps.proveedores.services.business_service import (
    CuentasPagarBusinessService,
    ProveedorBusinessService,
    RepresentanteBusinessService,
)
from apps.proveedores.services.crud_service import (
    ProveedorCRUDService,
    RepresentanteCRUDService,
)
from apps.proveedores.services.selectors import (
    CuentasPagarSelector,
    ProveedorSelector,
    RepresentanteSelector,
)


class ProveedorServiceMixin(BaseServiceMixin):
    """
    Service mixin para Proveedor ViewSet.
    Hereda de BaseServiceMixin para get_qs_list(), get_qs_detail(), etc.
    """

    selector_class = ProveedorSelector
    business_service_class = ProveedorBusinessService
    crud_service_class = ProveedorCRUDService

    @property
    def proveedor_selector(self):
        return self.selector_class()

    @property
    def proveedor_service(self):
        return self.business_service_class()

    @property
    def proveedor_crud(self):
        return self.crud_service_class()


class CuentasPagarServiceMixin:
    """
    Mixin que inyecta cuentas_pagar_selector y cuentas_pagar_service en CuentasPagarViewSet.
    Proporciona acceso al selector Zero-Waste y al business service de Cuentas por Pagar.
    """

    @property
    def cuentas_pagar_selector(self) -> CuentasPagarSelector:
        return CuentasPagarSelector()

    @property
    def cuentas_pagar_service(self):
        return CuentasPagarBusinessService()


class RepresentanteServiceMixin(BaseServiceMixin):
    """
    Service mixin para Representante ViewSet (v3.17.0).
    Inyecta selector, business service y CRUD service.
    """

    selector_class = RepresentanteSelector
    business_service_class = RepresentanteBusinessService
    crud_service_class = RepresentanteCRUDService

    @property
    def representante_selector(self):
        return self.selector_class()

    @property
    def representante_service(self):
        return self.business_service_class()

    @property
    def representante_crud(self):
        return self.crud_service_class()
