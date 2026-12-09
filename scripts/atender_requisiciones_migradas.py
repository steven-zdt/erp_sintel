"""
G4-02: las solicitudes de compra de migracion (MIGREQ-*) quedaron APROBADA ("lista para ordenar") con el 100 %
de sus items ordenados. Las deriva a su estado real (ATENDIDA) con `recalcular_estado`, que deja el
historial de estados. Solo toca requisiciones cuyos items estan todos atendidos.

    python scripts/djrun.py --revertir scripts/atender_requisiciones_migradas.py        # simulacion
    ATENDER_APLICAR=1 python scripts/djrun.py scripts/atender_requisiciones_migradas.py
"""

import os

from apps.compras.requisiciones.models import RequisicionCompra
from apps.compras.requisiciones.services.business_service import RequisicionCompraBusinessService

APLICAR = os.environ.get("ATENDER_APLICAR") == "1"
n = 0
for r in RequisicionCompra.objects.filter(
    numero_documento__startswith="MIGREQ-", estado=RequisicionCompra.Estado.APROBADA
):
    antes = r.estado
    if APLICAR:
        r = RequisicionCompraBusinessService.recalcular_estado(r)
    else:
        items = list(r.items.all())
        if not items or not all(
            (i.cantidad_ordenada + i.cantidad_cancelada) >= i.cantidad_aprobada for i in items
        ):
            continue
    if not APLICAR or r.estado != antes:
        n += 1
print(f"{n} requisiciones {'atendidas' if APLICAR else 'a pasar a ATENDIDA (SIMULACION)'}.")
