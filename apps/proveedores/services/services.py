"""
Backward-compatibility layer for Proveedores services.
[ARCHITECTURE v3.5] Direct usage of specialized services is preferred.
"""

from apps.proveedores.models import Proveedor
from apps.proveedores.services.business_service import ProveedorBusinessService
from apps.proveedores.services.selectors import ProveedorSelector


def crear_proveedor(data):
    """
    Backward-compatibility function returning (proveedor, creado) for TestIdempotencia.
    """

    # Check if exists by numero_documento to determine if created
    nit = data.get("numero_documento") or data.get("nit")
    if nit:
        nit = str(nit).strip().upper()
        existing = Proveedor.objects.filter(numero_documento=nit).exists()
    else:
        existing = False

    creado = not existing
    service = ProveedorBusinessService()

    proveedor, _ = service.registrar_proveedor_con_contactos(dict(data), None)
    return proveedor, creado


def actualizar_proveedor(proveedor, data):
    """
    Backward-compatibility function to update a provider.
    """
    service = ProveedorBusinessService()
    return service.actualizar_proveedor(proveedor, data)


def qs_list(search=None):
    """
    Backward-compatibility function to get list of providers.
    """
    return ProveedorSelector.get_list(search)
