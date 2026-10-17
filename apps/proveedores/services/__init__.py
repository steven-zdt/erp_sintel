"""
Servicios de proveedores v3.5+ - Modular Export.
Incluye v3.17.0: Representante Business Service.
"""

from .api_mixins import ProveedorServiceMixin, RepresentanteServiceMixin
from .business_service import ProveedorBusinessService, RepresentanteBusinessService
from .crud_service import ProveedorCRUDService, RepresentanteCRUDService
from .selectors import (
    DETAIL_FIELDS,
    DETAIL_FIELDS_REPRESENTANTE,
    LIST_FIELDS,
    LIST_FIELDS_REPRESENTANTE,
    ProveedorSelector,
    RepresentanteSelector,
)
from .services import (
    actualizar_proveedor as _svc_actualizar_proveedor,
)
from .services import (
    crear_proveedor as _svc_crear_proveedor,
)
from .services import (
    qs_list as _svc_qs_list,
)


# Legacy wrappers for test_proveedores_api_and_service
def crear_proveedor(data):
    """Legacy wrapper returning just the provider instance for compatibility."""
    prov, _ = _svc_crear_proveedor(data)
    return prov


def actualizar_proveedor(proveedor, data):
    """Legacy wrapper to update a provider."""
    return _svc_actualizar_proveedor(proveedor, data)


def qs_list(search=None):
    """Legacy wrapper to get queryset list."""
    return _svc_qs_list(search)


__all__ = [
    # Proveedor (v3.5+)
    "ProveedorSelector",
    "ProveedorCRUDService",
    "ProveedorBusinessService",
    "ProveedorServiceMixin",
    "LIST_FIELDS",
    "DETAIL_FIELDS",
    # Representante (v3.17.0)
    "RepresentanteSelector",
    "RepresentanteCRUDService",
    "RepresentanteBusinessService",
    "RepresentanteServiceMixin",
    "LIST_FIELDS_REPRESENTANTE",
    "DETAIL_FIELDS_REPRESENTANTE",
    # Legacy
    "crear_proveedor",
    "actualizar_proveedor",
    "qs_list",
]
