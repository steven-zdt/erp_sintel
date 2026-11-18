"""Backfill de las columnas estructuradas de impuestos en los movimientos contables ya
existentes (Fase 1: "la tabla de movimientos registra valores reales").

Los extractores emiten el IVA y las retenciones como lineas propias cuya descripcion es
el tipo exacto ("IVA_DESCONTABLE", "IVA_GENERADO", "RETEFUENTE", "RETEICA"). De ahi se
rellena la columna estructurada con el valor exacto del movimiento (su debe/haber). No
se deriva base_iva en el historico (los movimientos nuevos la traen del Contabilizador).
Solo rellena columnas vacias/0 (idempotente). Correr dentro del contenedor web; dry-run
con djrun --revertir.
"""

from __future__ import annotations

from decimal import Decimal

from apps.contabilidad.models import MovimientoContable

MAP = {
    "IVA_GENERADO": "iva_generado",
    "IVA_DESCONTABLE": "iva_descontable",
    "RETEFUENTE": "retefuente",
    "RETEICA": "reteica",
}
CERO = Decimal("0")


def main() -> None:
    qs = MovimientoContable.objects.filter(descripcion__in=list(MAP.keys()))
    total = qs.count()
    actualizados = 0
    for m in qs.iterator():
        col = MAP.get((m.descripcion or "").strip())
        if not col:
            continue
        valor = m.debe if m.debe else m.haber
        if not valor or (getattr(m, col) or CERO) != CERO:
            continue
        setattr(m, col, valor)
        m.save(update_fields=[col, "updated_at"])
        actualizados += 1

    print(f"Movimientos con descripcion de impuesto: {total} | actualizados: {actualizados}")
    # Totales resultantes
    from django.db.models import Sum

    agg = MovimientoContable.objects.aggregate(
        g=Sum("iva_generado"), d=Sum("iva_descontable"), rf=Sum("retefuente"), ri=Sum("reteica")
    )
    print(
        f"Totales columnas -> iva_generado={agg['g'] or 0:,.0f} "
        f"iva_descontable={agg['d'] or 0:,.0f} retefuente={agg['rf'] or 0:,.0f} reteica={agg['ri'] or 0:,.0f}"
    )


main()
