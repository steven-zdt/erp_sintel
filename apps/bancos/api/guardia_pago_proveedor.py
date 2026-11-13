"""
D-P2 (decision del usuario 2026-11-13): pagar a un proveedor lo aplica un ADMIN. Un OPERADOR registra el pago en
Cuentas por pagar y queda pendiente de aprobacion; aplicarlo desde Bancos seria la puerta trasera de esa regla.
"""

from rest_framework import status
from rest_framework.response import Response

TIPOS_QUE_PAGAN_PROVEEDOR = ("FACTURA_COMPRA", "CUENTA_POR_PAGAR")


def respuesta_si_no_es_admin(request):
    """None si el usuario es ADMIN; si no, un 403 con el motivo y el camino correcto."""
    if getattr(request.user, "rol", None) == "ADMIN":
        return None
    return Response(
        {
            "error": "pago_proveedor_requiere_admin",
            "message": (
                "Aplicar un movimiento a una factura de compra paga a un proveedor y lo hace un ADMIN. "
                "Registre el pago en Cuentas por pagar: queda pendiente hasta que un ADMIN lo apruebe."
            ),
        },
        status=status.HTTP_403_FORBIDDEN,
    )
