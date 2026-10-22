"""Calculo del margen de rentabilidad (utilidad / valor del contrato, en %)."""

from decimal import Decimal

# Los campos margen_rentabilidad y margen_planeado guardan max_digits=5, decimal_places=2.
MARGEN_MAXIMO = Decimal("999.99")
CERO = Decimal("0.00")


def calcular_margen(utilidad: Decimal, valor_contrato: Decimal) -> Decimal:
    """Margen en % acotado al rango del campo (+-999,99).

    Con costos muy por encima del contrato el margen real se sale de rango y el UPDATE fallaba con
    DataError (500 al agregar un item de presupuesto o un gasto). La utilidad exacta se conserva
    en utilidad_estimada / utilidad_planeada.
    """
    if not valor_contrato or valor_contrato <= 0:
        return CERO
    margen = (Decimal(utilidad) / Decimal(valor_contrato)) * Decimal("100.00")
    return max(-MARGEN_MAXIMO, min(MARGEN_MAXIMO, margen)).quantize(Decimal("0.01"))
