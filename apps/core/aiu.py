"""
Unica formula de los totales con o sin AIU (cotizaciones: `CotizacionService.calcular_totales` y el PDF;
ventas: la venta que nace de una cotizacion AIU; `cotizacion_editor.js::calculateTotals` replica la regla).
Vive en core para que cotizaciones y ventas la compartan sin un ciclo entre apps.

- Normal: IVA = neto x IVA %; total = neto + IVA.
- AIU (decision del usuario 2026-11-18): cada item lleva su IVA (valor con IVA = subtotal x (1 + IVA %));
  la base es la suma de los items CON IVA; Administracion, Imprevistos y Utilidad = base x su %;
  el IVA va SOLO sobre la utilidad; total = base + A + I + U + IVA.

Ejemplo: items 1.000.000 sin IVA, A 10 / I 5 / U 5, IVA 19 -> 1.190.000 + 119.000 + 59.500 + 59.500
+ 11.305 = 1.439.305.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

TIPOS = ("PRODUCTO", "MATERIAL", "SERVICIO")
_CIEN = Decimal("100")
_CENTAVO = Decimal("0.01")


def _q(valor: Decimal) -> Decimal:
    return valor.quantize(_CENTAVO, rounding=ROUND_HALF_UP)


def _d(valor) -> Decimal:
    return Decimal(str(valor or 0))


def valor_con_iva(subtotal, iva_pct) -> Decimal:
    """Valor de un item (o rubro) con su IVA."""
    return _q(_d(subtotal) * (1 + _d(iva_pct) / _CIEN))


def calcular_resumen(
    subtotales_por_tipo: dict,
    iva_pct,
    aplica_aiu: bool,
    admin_pct=0,
    imprevistos_pct=0,
    utilidad_pct=0,
) -> dict:
    """Desglose de la cotizacion. `subtotales_por_tipo`: {tipo_item: subtotal sin IVA}."""
    iva_pct = _d(iva_pct)
    subtotales = {t: _d(subtotales_por_tipo.get(t)) for t in TIPOS}
    for tipo, valor in subtotales_por_tipo.items():  # tipos fuera de los 3 conocidos
        if tipo not in subtotales:
            subtotales[tipo] = _d(valor)
    neto = sum(subtotales.values(), Decimal("0"))

    if not aplica_aiu:
        iva = neto * iva_pct / _CIEN
        rubros = {t: {"valor": _q(v), "pct": _pct(v, neto)} for t, v in subtotales.items()}
        return {
            "aplica_aiu": False,
            "neto": _q(neto),
            "rubros": rubros,
            "base": _q(neto),
            "admin": Decimal("0.00"),
            "imprevistos": Decimal("0.00"),
            "utilidad": Decimal("0.00"),
            "iva_pct": iva_pct,
            "iva": _q(iva),
            "total": _q(neto) + _q(iva),
        }

    con_iva = {t: v * (1 + iva_pct / _CIEN) for t, v in subtotales.items()}
    base = sum(con_iva.values(), Decimal("0"))
    admin = base * _d(admin_pct) / _CIEN
    imprevistos = base * _d(imprevistos_pct) / _CIEN
    utilidad = base * _d(utilidad_pct) / _CIEN
    iva = utilidad * iva_pct / _CIEN
    rubros = {t: {"valor": _q(v), "pct": _pct(v, base)} for t, v in con_iva.items()}
    return {
        "aplica_aiu": True,
        "neto": _q(neto),
        "rubros": rubros,
        "base": _q(base),
        "admin": _q(admin),
        "imprevistos": _q(imprevistos),
        "utilidad": _q(utilidad),
        "iva_pct": iva_pct,
        "iva": _q(iva),
        # suma de las partes ya redondeadas: el desglose que ve el cliente cuadra al centavo
        "total": _q(base) + _q(admin) + _q(imprevistos) + _q(utilidad) + _q(iva),
    }


def _pct(valor: Decimal, total: Decimal) -> Decimal:
    if not total:
        return Decimal("0.0")
    return (valor / total * _CIEN).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
