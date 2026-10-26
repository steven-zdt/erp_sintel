"""Division de un rango de fechas en periodos para el escaneo completo de un buzon.

Un escaneo de meses de correo no se hace de una sola vez: se parte en periodos (por defecto meses calendario) y
cada periodo se recorre en lotes (tope de archivos por lote, presupuesto de tiempo). Funcion pura, sin Django.
"""

from __future__ import annotations

import calendar
from datetime import date, timedelta

MAX_PERIODOS = 60  # tope de seguridad: 5 anos de meses


def dividir_en_periodos(
    date_from: date, date_to: date, tipo: str = "mes"
) -> list[tuple[date, date]]:
    """Periodos consecutivos y sin traslape que cubren [date_from, date_to], ambos inclusive.

    tipo="mes": meses calendario (el primero y el ultimo se recortan al rango pedido).
    tipo="semana": bloques de 7 dias desde date_from.
    """
    if date_from > date_to:
        raise ValueError("La fecha inicial no puede ser posterior a la final.")
    periodos: list[tuple[date, date]] = []
    inicio = date_from
    while inicio <= date_to:
        if tipo == "mes":
            fin = date(inicio.year, inicio.month, calendar.monthrange(inicio.year, inicio.month)[1])
        elif tipo == "semana":
            fin = inicio + timedelta(days=6)
        else:
            raise ValueError(f"tipo de periodo no soportado: {tipo}")
        fin = min(fin, date_to)
        periodos.append((inicio, fin))
        if len(periodos) > MAX_PERIODOS:
            raise ValueError(
                f"El rango tiene mas de {MAX_PERIODOS} periodos: use un rango mas corto."
            )
        inicio = fin + timedelta(days=1)
    return periodos
