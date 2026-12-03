"""Solo lectura: coherencia Factura / CuentasPagar / PagoProveedor en compras (Fase 0 del plan de CxP)."""

from collections import Counter, defaultdict
from decimal import Decimal as D

from django.db.models import Sum

from apps.bancos.models import MovimientoBancarioAplicacion
from apps.facturas.models import Factura
from apps.proveedores.models import CuentasPagar, PagoProveedor

cx = list(CuentasPagar.objects.all())
print(
    "CxP total",
    len(cx),
    "| por estado_pago",
    dict(Counter(c.estado_pago for c in cx)),
    "| anuladas",
    sum(c.anulada for c in cx),
)
print("CxP por tipo_deuda", dict(Counter(c.tipo_deuda for c in cx)))
print(
    "CxP con factura_uuid",
    sum(1 for c in cx if c.factura_uuid),
    "| sin factura (manual/OC)",
    sum(1 for c in cx if not c.factura_uuid),
)
pp = PagoProveedor.objects.all()
print(
    "PagoProveedor",
    pp.count(),
    "| por origen",
    dict(Counter(pp.values_list("origen", flat=True))),
    "| contabilizar=False",
    pp.filter(contabilizar=False).count(),
    "| monto<0 (reversos)",
    pp.filter(monto__lt=0).count(),
)
sumas = defaultdict(lambda: D(0))
for cuenta_id, m in pp.values_list("cuenta_pagar_id", "monto"):
    sumas[cuenta_id] += m
dif_pagos = [
    (c.numero_factura, c.valor_pagado, sumas[c.id]) for c in cx if c.valor_pagado != sumas[c.id]
]
print("CxP donde valor_pagado != suma(PagoProveedor):", len(dif_pagos), dif_pagos[:8])
fac = {
    f.uuid: f
    for f in Factura.objects.filter(uuid__in=[c.factura_uuid for c in cx if c.factura_uuid])
}
dif_fac = [
    (
        c.numero_factura,
        c.valor_pagado,
        fac[c.factura_uuid].valor_pagado,
        fac[c.factura_uuid].estado_pago,
    )
    for c in cx
    if c.factura_uuid in fac and c.valor_pagado != fac[c.factura_uuid].valor_pagado
]
print("CxP vs Factura.valor_pagado distintos:", len(dif_fac), dif_fac[:8])
tot = [
    (c.numero_factura, c.valor_total, fac[c.factura_uuid].total)
    for c in cx
    if c.factura_uuid in fac and c.valor_total != fac[c.factura_uuid].total
]
print("CxP.valor_total != Factura.total:", len(tot), tot[:8])
compras = Factura.objects.filter(naturaleza="COMPRA", estado="ACEPTADA").exclude(tipo="NC")
sin_cxp = [f.numero for f in compras if f.uuid not in {c.factura_uuid for c in cx}]
print("Facturas de compra ACEPTADA sin CxP:", len(sin_cxp), sin_cxp[:10])
print(
    "Facturas compra por estado_pago", dict(Counter(compras.values_list("estado_pago", flat=True)))
)
print(
    "PagoProveedor con origen LOTE (carga historica):",
    pp.filter(origen="LOTE").count(),
    "| MANUAL:",
    pp.filter(origen="MANUAL").count(),
    "| BANCO:",
    pp.filter(origen="BANCO").count()
    if "BANCO" in [o for o, _ in PagoProveedor.ORIGENES]
    else "n/a",
)
print(
    "Aplicaciones bancarias a CxP:",
    MovimientoBancarioAplicacion.objects.filter(
        tipo_referencia__in=["CUENTA_PAGAR", "FACTURA_COMPRA"]
    ).count()
    if True
    else "",
)
print(
    "tipos de referencia de aplicaciones:",
    dict(Counter(MovimientoBancarioAplicacion.objects.values_list("tipo_referencia", flat=True))),
)
print("Pagos de CxP 2026 total", pp.aggregate(s=Sum("monto"))["s"])
