"""Formato de cifras COP: punto de miles y coma decimal (123.568,05).

Convencion colombiana, inversa a la de EE. UU. Decision del usuario (2026-10-21; reemplaza la
de 2026-09-25, que pedia coma de miles). El lado JS usa `toLocaleString('es-CO')`, que produce
la misma forma; `apps/core/static/core/js/lib/dom-utils.js::formatCurrency` es el helper central.
"""

from decimal import Decimal, InvalidOperation


def formatear_numero_cop(valor, decimales: int = 2) -> str:
    """123568.05 -> '123.568,05'. Valor invalido o None -> 0 con los mismos decimales."""
    try:
        numero = Decimal(str(valor))
    except InvalidOperation, TypeError, ValueError:
        numero = Decimal(0)
    if not numero.is_finite():
        numero = Decimal(0)
    texto = f"{numero:,.{decimales}f}"
    return texto.replace(",", "\0").replace(".", ",").replace("\0", ".")


def formatear_cop(valor, decimales: int = 2) -> str:
    """123568.05 -> '$123.568,05' (sin espacio tras el $: evita saltos de linea en PDF)."""
    return f"${formatear_numero_cop(valor, decimales)}"
