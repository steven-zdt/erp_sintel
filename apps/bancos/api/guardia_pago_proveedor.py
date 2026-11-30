"""
D-P2 (decision del usuario 2026-11-13): pagar a un proveedor lo aplica un ADMIN. Un OPERADOR registra el pago en
Cuentas por pagar y queda pendiente de aprobacion; aplicarlo desde Bancos seria la puerta trasera de esa regla.
Tambien cambiar o quitar ese pago (H13-6) y conciliar el movimiento contra la factura de compra. Quitar un
prestamo ya contabilizado borra su asiento, y eso es de ADMIN (H13-7).
"""

from rest_framework import status
from rest_framework.response import Response

TIPOS_QUE_PAGAN_PROVEEDOR = ("FACTURA_COMPRA", "CUENTA_POR_PAGAR")


def _es_admin(request) -> bool:
    return getattr(request.user, "rol", None) == "ADMIN"


def _denegado(error: str, message: str):
    return Response({"error": error, "message": message}, status=status.HTTP_403_FORBIDDEN)


def respuesta_si_no_es_admin(request):
    """None si el usuario es ADMIN; si no, un 403 con el motivo y el camino correcto."""
    if _es_admin(request):
        return None
    return _denegado(
        "pago_proveedor_requiere_admin",
        "Aplicar, cambiar o quitar desde Bancos el pago de una factura de compra lo hace un ADMIN. "
        "Registre el pago en Cuentas por pagar: queda pendiente hasta que un ADMIN lo apruebe.",
    )


def conciliacion_mueve_pago_a_proveedor(transaccion, datos) -> bool:
    """True si la conciliacion pedida cambia la factura o la marca `conciliado` y la factura anterior o la
    nueva es de compra: eso abona o reversa el pago a un proveedor. Cambiar solo las notas no."""
    antes = (transaccion.factura_uuid, bool(transaccion.conciliado))
    despues = (
        datos.get("factura_uuid", transaccion.factura_uuid),
        bool(datos.get("conciliado", transaccion.conciliado)),
    )
    facturas = [uuid for uuid in (antes[0], despues[0]) if uuid]
    if antes == despues or not facturas:
        return False
    from apps.facturas.models import Factura

    return Factura.objects.filter(uuid__in=facturas, naturaleza="COMPRA").exists()


def respuesta_si_quita_prestamo_contabilizado(request, aplicacion):
    """None si se puede quitar; 403 si no es ADMIN y la aplicacion es un prestamo que ya tiene asiento."""
    if aplicacion.tipo_referencia != "PRESTAMO_RECIBIDO" or _es_admin(request):
        return None
    from apps.contabilidad.services.business_service import ContabilidadBusinessService

    if not ContabilidadBusinessService.tiene_asiento_de_origen(
        "bancos", "MovimientoBancarioAplicacion", aplicacion.pk
    ):
        return None
    return _denegado(
        "prestamo_contabilizado_requiere_admin",
        "Este préstamo ya está contabilizado: quitarlo borra su asiento y lo hace un ADMIN.",
    )
