"""
Iguala a su factura los totales de las ventas vinculadas cuya factura es AIU (el IVA va solo sobre la utilidad) y
que quedaron con subtotal x 19 % (bug corregido 2026-10-31 en `VentaCRUDService.vincular_factura`).

Uso (con scripts/djrun.py):
    python scripts/djrun.py scripts/corregir_ventas_aiu.py                       # solo informa
    python scripts/djrun.py --revertir scripts/corregir_ventas_aiu.py --aplicar  # todo, y se deshace
    python scripts/djrun.py scripts/corregir_ventas_aiu.py --aplicar             # escribe

`--excluir NUM[,NUM]` deja fuera facturas por numero (FV318: decision del usuario 2026-10-28, su cabecera no
coincide con su item y no se contabiliza). Solo toca subtotal/impuestos/total_neto de Venta; las retenciones de una
venta facturada no se recalculan: se listan para revision.
"""

import sys
from decimal import Decimal

from django.db import transaction

from apps.contabilidad.models import Retencion
from apps.facturas.services.aiu import analisis_iva
from apps.ventas.models import Venta

APLICAR = "--aplicar" in sys.argv
EXCLUIR = set()
if "--excluir" in sys.argv:
    EXCLUIR = set(sys.argv[sys.argv.index("--excluir") + 1].split(","))

n = 0
with transaction.atomic():
    for v in Venta.objects.filter(factura_asociada__isnull=False).select_related(
        "factura_asociada"
    ):
        f = v.factura_asociada
        total_f = f.subtotal + f.impuestos
        if abs(v.total_neto - total_f) <= Decimal("0.01") and abs(
            v.impuestos - f.impuestos
        ) <= Decimal("0.01"):
            continue
        aiu = analisis_iva(f)
        marca = "AIU" if aiu["es_aiu"] else "NORMAL"
        excluida = f.numero in EXCLUIR
        print(
            f"venta {v.id} ({v.estado}) factura {f.numero} [{marca}]: sub {v.subtotal} -> {f.subtotal} | "
            f"iva {v.impuestos} -> {f.impuestos} | total {v.total_neto} -> {total_f}"
            + ("  ** EXCLUIDA" if excluida else "")
        )
        rets = list(
            Retencion.objects.filter(
                documento_origen_app="ventas",
                documento_origen_modelo="Venta",
                documento_origen_id=v.id,
            ).values_list("tipo", "base", "monto")
        )
        if rets:
            print(f"     retenciones de la venta (revisar, no se recalculan): {rets}")
        if excluida or not APLICAR:
            continue
        Venta.objects.filter(pk=v.pk).update(
            subtotal=f.subtotal, impuestos=f.impuestos, total_neto=total_f
        )
        n += 1
print("VENTAS", "CORREGIDAS" if APLICAR else "A CORREGIR (simulacion)", n)
