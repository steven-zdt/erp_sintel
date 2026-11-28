"""Saldo de un documento por cobrar o por pagar a una fecha pasada."""

from datetime import date
from decimal import Decimal

from django.db.models import Q, Sum


def saldos_al_corte(documentos, pagos, llave_pago: str, corte: date, *campos: str) -> list[dict]:
    """Los `documentos` emitidos hasta el `corte` con su `saldo_corte`: el saldo actual mas lo que se les pago
    despues. Las retenciones o notas registradas despues del corte no se devuelven.

    `pagos` es el detalle fechado (con `fecha` y `monto`) y `llave_pago` su campo que apunta al documento.
    """
    posteriores = dict(
        pagos.filter(fecha__gt=corte)
        .values_list(llave_pago)
        .annotate(total=Sum("monto"))
        .values_list(llave_pago, "total")
    )
    filas = list(
        documentos.filter(Q(fecha_emision__lte=corte) | Q(fecha_emision__isnull=True)).values(
            "id", "saldo", *campos
        )
    )
    for fila in filas:
        fila["saldo_corte"] = fila["saldo"] + posteriores.get(fila["id"], Decimal("0"))
    return filas
