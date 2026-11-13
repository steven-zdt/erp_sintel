"""
Guard contra el doble pago entre Bancos y Cartera (decision del usuario 2026-11-11: BANCOS ES LA AUTORIDAD).

El mismo dinero puede llegar por dos caminos: el comprobante del correo (Cartera lo confirma como pago origen
CORREO) y el movimiento del extracto (Bancos lo aplica a la factura y Cartera registra un pago origen BANCOS).
Con Bancos como autoridad:

- Si el soporte del correo ya esta vinculado a un movimiento del extracto, el pago se registra desde Bancos;
  Cartera no lo confirma desde el correo (`validar_confirmacion_desde_correo`).
- Bancos no aplica a una factura de venta un movimiento cuyo soporte ya genero un pago vigente en Cartera
  (`validar_aplicacion_bancaria`): primero hay que reversar ese pago en Cartera.
"""

from __future__ import annotations

from rest_framework.exceptions import ValidationError


def soportes_con_pago_en_cartera(soporte_uuids) -> set[str]:
    """UUIDs (texto) de los soportes que tienen un pago CONFIRMADO vigente en Cartera."""
    from apps.clientes.models import PagoCliente

    uuids = [u for u in soporte_uuids if u]
    if not uuids:
        return set()
    return {
        str(u)
        for u in PagoCliente.objects.filter(
            soporte_correo_uuid__in=uuids, estado="CONFIRMADO", monto__gt=0
        ).values_list("soporte_correo_uuid", flat=True)
    }


def validar_aplicacion_bancaria(transaccion, tipo_referencia: str) -> None:
    """Bancos no aplica un cobro que ya entro a Cartera por su comprobante del correo."""
    from apps.bancos.models import SoportePagoCorreo

    if tipo_referencia != "FACTURA_VENTA":
        return
    soportes = list(
        SoportePagoCorreo.objects.filter(transaccion=transaccion).values_list("uuid", flat=True)
    )
    if soportes_con_pago_en_cartera(soportes):
        raise ValidationError(
            {
                "transaccion": (
                    "Este movimiento ya se registro en Cartera desde su comprobante del correo. "
                    "Bancos es la autoridad del pago: reverse ese pago en Cartera y aplique el "
                    "movimiento desde Bancos."
                ),
                "code": "doble_pago",
            }
        )


def validar_confirmacion_desde_correo(soporte) -> None:
    """Cartera no confirma desde el correo un pago que ya tiene su movimiento en el extracto."""
    tx = soporte.transaccion
    if tx is None:
        return
    raise ValidationError(
        {
            "soporte_uuid": [
                f"Este pago ya esta en el extracto bancario (movimiento del {tx.fecha:%d/%m/%Y} "
                f"por ${round(tx.valor):,}".replace(",", ".")
                + "). Bancos es la autoridad del pago: registrelo desde Bancos."
            ],
            "code": "registrar_desde_bancos",
        }
    )


def validar_aplicacion_bancaria_egreso(
    transaccion, tipo_referencia: str, referencia_uuid, monto
) -> None:
    """Simetrico del guard de cobros (Entrega 2 de CxP): Bancos no aplica a una factura de compra un debito cuyo
    pago ya se registro a mano o en lote (mismo monto y misma fecha, origen MANUAL/LOTE): seria pagar dos veces
    el mismo dinero. Primero hay que reversar ese pago en Cuentas por Pagar."""
    if tipo_referencia != "FACTURA_COMPRA" or not referencia_uuid:
        return
    from apps.proveedores.models import PagoProveedor

    previo = PagoProveedor.objects.filter(
        cuenta_pagar__factura_uuid=referencia_uuid,
        estado="CONFIRMADO",
        monto=monto,
        fecha=transaccion.fecha,
        origen__in=["MANUAL", "LOTE", "CORREO"],
    ).first()
    if previo is not None:
        raise ValidationError(
            {
                "transaccion": (
                    "Esta factura ya tiene un pago registrado por el mismo valor y fecha "
                    f"(origen {previo.origen}). Bancos es la autoridad del pago: reverse ese pago en "
                    "Cuentas por Pagar y aplique el movimiento desde Bancos."
                ),
                "code": "doble_pago",
            }
        )
