"""
Factura normal o con AIU (Administracion, Imprevistos y Utilidad).

En una factura con AIU (contratos de obra, vigilancia, aseo...) el IVA no va sobre el subtotal sino solo sobre la
utilidad: FST355 tiene subtotal 3.819.484 (con A 4 %, I 2 %, U 5 % = 190.974,20) e IVA 19 % = 36.285,10. El IVA de la
factura es el del documento fiscal y no se recalcula; aqui solo se deduce la base gravable real (IVA / tarifa) para
distinguirla de una factura normal (base gravable = subtotal).
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Any

TARIFA_GENERAL = Decimal("19")
# Por debajo de esto la base gravable ya no es el subtotal (redondeos y lineas exentas sueltas quedan por encima).
UMBRAL_AIU = Decimal("0.90")


def analisis_iva(factura) -> dict[str, Any]:
    """{es_aiu, tarifa, base_gravable, porcentaje_gravado} de una factura (sin consultar su XML)."""
    tarifas = [t for t in factura.items.values_list("porcentaje_iva", flat=True) if t and t > 0]
    tarifa = max(tarifas) if tarifas else TARIFA_GENERAL
    subtotal = factura.subtotal or Decimal("0")
    impuestos = factura.impuestos or Decimal("0")
    if impuestos <= 0 or subtotal <= 0:
        return {"es_aiu": False, "tarifa": None, "base_gravable": None, "porcentaje_gravado": None}
    base = (impuestos * 100 / tarifa).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    proporcion = base / subtotal
    return {
        # Varias tarifas (5 % y 19 %) tambien bajan la proporcion: solo es AIU con una sola tarifa.
        "es_aiu": proporcion < UMBRAL_AIU and len(set(tarifas)) <= 1,
        "tarifa": tarifa,
        "base_gravable": base,
        "porcentaje_gravado": (proporcion * 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
    }
