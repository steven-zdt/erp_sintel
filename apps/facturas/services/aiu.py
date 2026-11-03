"""
Factura normal o con AIU (Administracion, Imprevistos y Utilidad).

En una factura con AIU (contratos de obra, vigilancia, aseo...) el IVA no va sobre el subtotal sino solo sobre la
utilidad: FST355 tiene subtotal 3.819.484 (con A 4 %, I 2 %, U 5 % = 190.974,20) e IVA 19 % = 36.285,10. El IVA de la
factura es el del documento fiscal y no se recalcula; aqui solo se deduce la base gravable real (IVA / tarifa) para
distinguirla de una factura normal (base gravable = subtotal).

Gotcha conocido (FV318, decision del usuario 2026-11-03): AIU detecta bien la base gravable usando
Factura.subtotal/impuestos de cabecera, pero el sistema NO modela ningun descuento de cabecera -- no
existe un campo `descuento` en `Factura` ni en `ItemFactura`, y el parser UBL
(`services/document_parser/xml_parser/parser.py`) nunca extrae `AllowanceCharge`: el `subtotal` que se
guarda es `LineExtensionAmount` y el `total` es `PayableAmount` del XML, tal cual, sin descomponer
ningun descuento. FV318 es AIU Y tiene un descuento de cabecera (item.subtotal=1.679.522, pero el
contrato real, ya con el descuento aplicado, es subtotal=241.851,17; el IVA del 19 % va sobre
$12.092,58 = 5 % de ese subtotal YA con descuento). Como el parser nunca separo ese descuento,
`Factura.subtotal` quedo con el valor correcto (post-descuento, tal como vino en `LineExtensionAmount`
del XML real), pero `ItemFactura` conserva el valor de linea pre-descuento (1.679.522) porque esa es
la cantidad que trae la linea del XML -- de ahi que una vista que sume items en vez de usar la
cabecera de la Factura (como hacia `Venta` antes de `VentaCRUDService.vincular_factura()`, o como
haria cualquier reporte nuevo que no se apoye en `Factura.subtotal/impuestos/total`) calcule mal.
Mientras no exista un campo real de descuento, **cualquier calculo de totales de una Factura debe
usar `Factura.subtotal/impuestos/total` de cabecera, nunca sumar `ItemFactura`** -- es la unica
fuente ya neta de descuento. Si en el futuro aparecen mas facturas con este patron, el trabajo
pendiente es extraer `AllowanceCharge` del XML y modelarlo (campo `descuento` en `Factura` y/o
`ItemFactura`) en vez de seguir confiando en que el subtotal de cabecera ya viene neto.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Any

TARIFA_GENERAL = Decimal("19")
# Por debajo de esto la base gravable ya no es el subtotal (redondeos y lineas exentas sueltas quedan por encima).
UMBRAL_AIU = Decimal("0.90")


def analisis_iva(factura) -> dict[str, Any]:
    """{es_aiu, tarifa, base_gravable, porcentaje_gravado} de una factura (sin consultar su XML)."""
    tarifas_todas = list(factura.items.values_list("porcentaje_iva", flat=True))
    tarifas_no_cero = [t for t in tarifas_todas if t and t > 0]
    tarifa = max(tarifas_no_cero) if tarifas_no_cero else TARIFA_GENERAL
    subtotal = factura.subtotal or Decimal("0")
    impuestos = factura.impuestos or Decimal("0")
    if impuestos <= 0 or subtotal <= 0:
        return {"es_aiu": False, "tarifa": None, "base_gravable": None, "porcentaje_gravado": None}
    base = (impuestos * 100 / tarifa).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    proporcion = base / subtotal
    return {
        # Varias tarifas -- INCLUIDO el 0 % de lineas excluidas/exentas -- tambien bajan la
        # proporcion: solo es AIU si TODAS las lineas comparten una unica tarifa, y esa tarifa no
        # es cero. Hallazgo real 2026-11-03 (PLAN_ACCION_AUDITORIA_FACTURAS.md, usando las
        # facturas AIU ya procesadas como ejemplo): antes de contar el 0 % aqui, 18 de 24 facturas
        # reales marcadas AIU eran facturas normales con una linea excluida/exenta mezclada
        # (telefonia, suscripciones de software, mercado) -- ver memoria.md 2026-11-03.
        "es_aiu": proporcion < UMBRAL_AIU and len(set(tarifas_todas)) == 1,
        "tarifa": tarifa,
        "base_gravable": base,
        "porcentaje_gravado": (proporcion * 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
    }
