"""
PLAN_SSOT_PAGOS_FACTURACION.md, Fase 2: escritura centralizada de pagos sobre Factura.

PagoFacturaService es ahora LA fuente real de Factura.valor_pagado/estado_pago.
`CuentasPagarBusinessService.registrar_abono` (compras) y `CarteraBusinessService.registrar_abono`
(ventas) delegan aqui cuando su fila esta vinculada a una Factura (factura_uuid) y despues
actualizan su propio valor_pagado/saldo/estado_pago como un espejo -- muchos consumidores
todavia leen esos campos directo (CuentasPagarSelector, CarteraSelector, smokes, otras apps);
la Fase 3 movera la UI a leer de Factura exclusivamente y retira esa duplicacion.

Una fila SIN factura_uuid (CxP manual creada desde una Orden de Compra aprobada sin factura
aun) sigue siendo autoritativa por si misma -- no hay Factura a la que delegar; ese camino no
se toca aqui.
"""

from decimal import Decimal

from django.db import transaction
from rest_framework.exceptions import ValidationError

from apps.facturas.models import Factura


def _estado_para(valor_pagado: Decimal, total: Decimal) -> str:
    if valor_pagado <= Decimal("0.00"):
        return Factura.EstadoPago.NO_PAGADA
    if valor_pagado >= total:
        return Factura.EstadoPago.PAGADA
    return Factura.EstadoPago.PAGO_PARCIAL


class PagoFacturaService:
    @staticmethod
    @transaction.atomic
    def registrar_abono(factura: Factura, monto, *, bloquear: bool = True) -> Factura:
        """
        Abona `monto` sobre `factura`: incrementa `valor_pagado` y recalcula `estado_pago`.
        Nunca sobrepaga -- rechaza con ValidationError si `monto` <= 0 o supera el saldo actual
        (mismo criterio que ya tenian CuentasPagar/Cartera, ahora centralizado aqui).

        `bloquear=False` cuando el caller YA tiene la Factura bajo `select_for_update()` en la
        misma transaccion (evita un segundo SELECT ... FOR UPDATE redundante sobre la misma fila).
        """
        if bloquear:
            factura = Factura.objects.select_for_update().get(pk=factura.pk)
        monto_dec = Decimal(str(monto))
        if monto_dec <= Decimal("0.00"):
            raise ValidationError({"monto": ["El monto del abono debe ser mayor a cero."]})
        if monto_dec > factura.saldo:
            raise ValidationError(
                {
                    "monto": [
                        f"El abono ({monto_dec}) supera el saldo pendiente de la factura "
                        f"({factura.saldo})."
                    ]
                }
            )
        factura.valor_pagado += monto_dec
        factura.estado_pago = _estado_para(factura.valor_pagado, factura.total)
        factura.save(update_fields=["valor_pagado", "estado_pago", "updated_at"])
        return factura

    @staticmethod
    @transaction.atomic
    def revertir_abono(factura: Factura, monto, *, bloquear: bool = True) -> Factura:
        """
        Reversa `monto` de lo abonado (nunca mas de lo pagado). Nunca lanza excepcion -- mismo
        criterio que los reversos de conciliacion bancaria de CxP/Cartera (una discrepancia no
        debe bloquear ni revertir una conciliacion ya validada por Bancos).
        """
        if bloquear:
            factura = Factura.objects.select_for_update().get(pk=factura.pk)
        try:
            monto_dec = Decimal(str(monto or "0"))
        except Exception:
            return factura
        if monto_dec <= Decimal("0.00") or factura.valor_pagado <= Decimal("0.00"):
            return factura
        reverso = min(monto_dec, factura.valor_pagado)
        factura.valor_pagado -= reverso
        factura.estado_pago = _estado_para(factura.valor_pagado, factura.total)
        factura.save(update_fields=["valor_pagado", "estado_pago", "updated_at"])
        return factura

    @staticmethod
    @transaction.atomic
    def ajustar_pagado(factura_id: int, menos: Decimal | None) -> None:
        """Al eliminar pagos: resta `menos` (negativo si se borra un reverso) de lo pagado; sin valor,
        la factura queda sin pagos."""
        factura = Factura.objects.select_for_update().filter(pk=factura_id).first()
        if factura is None:
            return
        cero = Decimal("0.00")
        pagado = cero if menos is None else max(factura.valor_pagado - menos, cero)
        factura.valor_pagado = min(pagado, factura.total)
        factura.estado_pago = _estado_para(factura.valor_pagado, factura.total)
        factura.save(update_fields=["valor_pagado", "estado_pago", "updated_at"])

    @staticmethod
    @transaction.atomic
    def pagar_completamente(factura: Factura, *, bloquear: bool = True) -> Factura:
        """Liquida el saldo restante de una sola vez (equivalente a abonar el saldo actual)."""
        if bloquear:
            factura = Factura.objects.select_for_update().get(pk=factura.pk)
        if factura.saldo <= Decimal("0.00"):
            return factura
        return PagoFacturaService.registrar_abono(factura, factura.saldo, bloquear=False)
