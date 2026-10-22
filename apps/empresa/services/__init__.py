"""
Service Layer de la app `empresa`.

`get_empresa_emisor_data()` es la SSoT de datos del emisor para facturas,
cotizaciones y ventas: no duplicar campos emisor_* en esas apps.
"""

from typing import Any

from apps.empresa.models import Empresa

from .business_service import AreaService, EmpresaService, MailInboxConfigService, SedeService
from .crud_service import get_empresa_data
from .mailbox_provider import MailboxCredentialsError, get_mailbox_config
from .selectors import AreaSelector, EmpresaSelector, MailInboxConfigSelector, SedeSelector

__all__ = [
    "EmpresaSelector",
    "SedeSelector",
    "AreaSelector",
    "MailInboxConfigSelector",
    "EmpresaService",
    "SedeService",
    "AreaService",
    "MailInboxConfigService",
    "MailboxCredentialsError",
    "get_mailbox_config",
    "EmpresaNotConfiguredError",
    "get_empresa_data",
    "get_empresa_emisor_data",
]


class EmpresaNotConfiguredError(Exception):
    """No existe Empresa o carece de NIT."""


def get_empresa_emisor_data() -> dict[str, Any]:
    empresa = (
        Empresa.objects.filter(singleton_key=1)
        .only("id", "nit", "razon_social", "dv", "direccion", "telefono", "email_contacto")
        .first()
    )
    if not empresa:
        raise EmpresaNotConfiguredError("Empresa no configurada: cree la Empresa y asigne NIT.")
    if not empresa.nit:
        raise EmpresaNotConfiguredError(
            f"Empresa '{empresa.razon_social}' existe pero no tiene NIT asignado."
        )

    return {
        "nit": str(empresa.nit),
        "razon_social": empresa.razon_social,
        "dv": empresa.dv or "",
        "nit_completo": f"{empresa.nit}-{empresa.dv}" if empresa.dv else str(empresa.nit),
        "direccion": empresa.direccion or "",
        "telefono": empresa.telefono or "",
        "email_contacto": empresa.email_contacto or None,
    }
